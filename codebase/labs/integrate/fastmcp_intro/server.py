"""Two offline MCP tools, plus opt-in ticket writes with bounded retries."""

import argparse
import json
import os
import sys

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
import httpx

from meridian_api import MeridianAPI

DISPUTES = {
    "4417": {
        "dispute_id": "4417",
        "dispute_type": "A",
        "merchant": "NORTHGATE DIGITAL",
    },
    "8120": {"dispute_id": "8120", "dispute_type": "B", "merchant": "CRESTLINE MOBILE"},
}
POLICIES = [
    "Reg E: provisional credit within 10 business days while investigating.",
    "Type-A unauthorized claims require fraud-evidence gathering.",
]


def create_server(
    analyst: str,
    *,
    api_key: str | None = None,
    base_url: str = "http://localhost:3100/api/v1",
    simulate_failures: bool = False,
    allow_remote_https: bool = False,
) -> FastMCP:
    if analyst not in ("a", "b"):
        raise ValueError("analyst must be 'a' or 'b'")
    mcp = FastMCP(
        "Meridian API server. This server can help you interact with meridian backend APIs and DBs"
    )
    company_knowlege = FastMCP("Company wide knowledge on various topics")

    def audit(action: str, resource: str, decision: str) -> None:
        # stdout belongs to the MCP protocol, not our audit output.
        print(
            json.dumps(
                {
                    "acting_identity": f"analyst_{analyst}",
                    "scope": f"type_{analyst}",
                    "action": action,
                    "resource": resource,
                    "decision": decision,
                }
            ),
            file=sys.stderr,
            flush=True,
        )

    @mcp.tool
    def lookup_dispute(dispute_id: str) -> dict[str, str]:
        """Look up a dispute if the startup analyst's scope permits it."""
        dispute = DISPUTES.get(dispute_id)

        allowed = dispute is not None and dispute["dispute_type"].lower() == analyst
        audit("lookup_dispute", f"dispute/{dispute_id}", "allow" if allowed else "deny")
        # Missing and out-of-scope records must have the same denial.
        if dispute is None or not allowed:
            raise ToolError("Access denied")
        return dispute

    @mcp.tool
    def search_policy(query: str) -> list[str]:
        """Search shared policy text; both analysts may read it."""
        audit("search_policy", f"policy?q={query}", "allow")
        return [text for text in POLICIES if query.lower() in text.lower()]

    if not api_key:
        return mcp
    api = MeridianAPI(
        analyst,
        api_key,
        base_url,
        simulate_failures,
        allow_remote_https=allow_remote_https,
    )

    @mcp.tool
    def create_ticket(
        dispute_id: str,
        subject: str,
        body: str,
        idem_key: str,
    ) -> dict[str, str | bool]:
        """Create a Meridian ticket; reuse idem_key to replay this write."""
        resource = f"dispute/{dispute_id}/tickets"
        try:
            result = api.create_ticket(dispute_id, subject, body, idem_key)
        except (httpx.HTTPError, json.JSONDecodeError, ToolError) as error:
            status = (
                error.response.status_code
                if isinstance(error, httpx.HTTPStatusError)
                else None
            )
            audit(
                "create_ticket",
                resource,
                "deny" if status in (401, 403, 404) else "error",
            )
            if isinstance(error, ToolError):
                raise
            detail = f"HTTP {status}" if status else type(error).__name__
            raise ToolError(f"Meridian write failed: {detail}") from None
        audit("create_ticket", resource, "allow")
        return result

    return mcp


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--analyst",
        choices=("a", "b"),
        required=True,
        help="Local teaching badge, NOT production authentication.",
    )
    parser.add_argument(
        "--enable-writes",
        action="store_true",
        help="Expose create_ticket against the local Meridian API.",
    )
    parser.add_argument(
        "--simulate-failures",
        action="store_true",
        help="Inject labelled demo failures around the first write.",
    )
    args = parser.parse_args()
    key = os.environ.get("MERIDIAN_API_KEY") if args.enable_writes else None
    if args.enable_writes and not key:
        parser.error("--enable-writes requires MERIDIAN_API_KEY")
    if args.simulate_failures and not args.enable_writes:
        parser.error("--simulate-failures requires --enable-writes")
    create_server(
        args.analyst,
        api_key=key,
        base_url=os.environ.get("MERIDIAN_BASE_URL", "http://localhost:3100/api/v1"),
        simulate_failures=args.simulate_failures,
    ).run(transport="stdio", show_banner=False)
