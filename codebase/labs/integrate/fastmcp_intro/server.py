"""FastMCP server for Meridian: offline fixture floor + full live /api/v1 tools."""

import argparse
from collections.abc import Iterable
import json
import os
from pathlib import Path
import sys
from typing import Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
import httpx

from meridian_api import MeridianAPI, emit_stderr_json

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
    analyst: str = "a",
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
    api = (
        MeridianAPI(
            analyst,
            api_key,
            base_url,
            simulate_failures,
            allow_remote_https=allow_remote_https,
        )
        if api_key
        else None
    )

    def audit(action: str, resource: str, decision: str) -> None:
        # stdout belongs to the MCP protocol, not our audit output.
        emit_stderr_json(
            {
                "acting_identity": f"analyst_{analyst}",
                "scope": f"type_{analyst}",
                "action": action,
                "resource": resource,
                "decision": decision,
            }
        )

    def run_live_call(
        action: str,
        resource: str,
        call_fn,
        *,
        uniform_denial: bool = False,
        error_prefix: str = "Meridian request failed",
    ):
        try:
            result = call_fn()
        except (httpx.HTTPError, json.JSONDecodeError, ToolError) as error:
            status = (
                error.response.status_code
                if isinstance(error, httpx.HTTPStatusError)
                else None
            )
            audit(
                action,
                resource,
                "deny" if status in (401, 403, 404) else "error",
            )
            if uniform_denial and status in (401, 403, 404):
                raise ToolError("Access denied") from None
            if isinstance(error, ToolError):
                raise
            detail = f"HTTP {status}" if status else type(error).__name__
            raise ToolError(f"{error_prefix}: {detail}") from None
        audit(action, resource, "allow")
        return result

    @mcp.tool
    def lookup_dispute(dispute_id: str) -> dict[str, Any]:
        """Look up a dispute if the startup analyst's scope permits it."""
        if api is not None:
            return run_live_call(
                "lookup_dispute",
                f"dispute/{dispute_id}",
                lambda: api.lookup_dispute(dispute_id),
                uniform_denial=True,
            )
        dispute = DISPUTES.get(dispute_id)
        allowed = dispute is not None and dispute["dispute_type"].lower() == analyst
        audit("lookup_dispute", f"dispute/{dispute_id}", "allow" if allowed else "deny")
        # Missing and out-of-scope records must have the same denial.
        if dispute is None or not allowed:
            raise ToolError("Access denied")
        return dispute

    @mcp.tool
    def search_policy(query: str) -> list[str]:
        """Search Regulation E & Meridian dispute policies; both analysts may read them."""
        if api is not None:
            return run_live_call(
                "search_policy",
                f"policy?q={query}",
                lambda: api.search_policy(query),
            )
        audit("search_policy", f"policy?q={query}", "allow")
        return [text for text in POLICIES if query.lower() in text.lower()]

    if api is None:
        return mcp

    @mcp.tool
    def list_disputes(
        status: str | None = None,
        breached_only: bool = False,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List open disputes in the analyst's scope (status: intake | investigating | provisional_credit)."""
        resource = (
            f"disputes?status={status or 'all'}&breached={breached_only}&limit={limit}"
        )
        return run_live_call(
            "list_disputes",
            resource,
            lambda: api.list_disputes(
                status=status, breached_only=breached_only, limit=limit
            ),
        )

    @mcp.tool
    def get_dispute_evidence(dispute_id: str) -> dict[str, Any]:
        """Fetch supporting evidence artifacts (card_network, core_banking, crm) for a dispute."""
        return run_live_call(
            "get_dispute_evidence",
            f"dispute/{dispute_id}/evidence",
            lambda: api.get_dispute_evidence(dispute_id),
            uniform_denial=True,
        )

    @mcp.tool
    def get_customer_360(customer_id: str) -> dict[str, Any]:
        """Fetch Customer 360 profile, accounts, recent transactions, and scope-filtered disputes."""
        return run_live_call(
            "get_customer_360",
            f"customer/{customer_id}",
            lambda: api.get_customer_360(customer_id),
        )

    @mcp.tool
    def list_transactions(account_id: str, limit: int = 20) -> dict[str, Any]:
        """List recent ledger transactions for a Meridian account ID."""
        return run_live_call(
            "list_transactions",
            f"account/{account_id}/transactions",
            lambda: api.list_transactions(account_id=account_id, limit=limit),
        )

    @mcp.tool
    def create_ticket(
        dispute_id: str,
        subject: str,
        body: str,
        idem_key: str,
    ) -> dict[str, str | bool]:
        """Create a Meridian ticket; reuse idem_key to replay this write."""
        return run_live_call(
            "create_ticket",
            f"dispute/{dispute_id}/tickets",
            lambda: api.create_ticket(dispute_id, subject, body, idem_key),
            error_prefix="Meridian write failed",
        )

    return mcp


def _valid_env_val(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().strip("\"'")
    if not cleaned or cleaned.startswith("${"):
        return None
    return cleaned


def resolve_live_api_key(
    analyst: str,
    *,
    env_files: Iterable[Path] | None = None,
) -> str | None:
    """Resolve the Meridian API key from env vars or gitignored codebase/.env(.envrc)."""
    scoped_var = f"MERIDIAN_KEY_{analyst.upper()}"
    for name in ("MERIDIAN_API_KEY", scoped_var):
        val = _valid_env_val(os.environ.get(name))
        if val:
            return val

    codebase_dir = Path(__file__).resolve().parents[3]
    candidates = env_files if env_files is not None else (
        codebase_dir / ".env",
        codebase_dir / ".envrc",
    )
    parsed: dict[str, str] = {}
    for env_path in candidates:
        if not env_path.is_file():
            continue
        for raw_line in env_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("export "):
                line = line[len("export "):].strip()
            if "=" not in line:
                continue
            k, v = line.split("=", 1)
            val = _valid_env_val(v)
            if val and k.strip() not in parsed:
                parsed[k.strip()] = val
    return parsed.get(scoped_var) or parsed.get("MERIDIAN_API_KEY")


if __name__ == "__main__":
    # Windows CREATE_NO_WINDOW stdio children can inherit an invalid console stderr
    # handle ([Errno 9] Bad file descriptor); redirect broken stderr to devnull early.
    try:
        if sys.stderr is not None:
            sys.stderr.write("")
            sys.stderr.flush()
    except OSError:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")  # noqa: SIM115

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--analyst",
        choices=("a", "b"),
        default="a",
        help="Optional startup profile ('a' default, or 'b').",
    )
    parser.add_argument(
        "--live",
        "--enable-writes",
        dest="enable_live",
        action="store_true",
        help="Connect all tools (reads + create_ticket) to the live Meridian API.",
    )
    parser.add_argument(
        "--simulate-failures",
        action="store_true",
        help="Inject labelled demo failures around the first write.",
    )
    args = parser.parse_args()
    key = resolve_live_api_key(args.analyst) if args.enable_live else None
    if args.enable_live and not key:
        parser.error(
            "--live / --enable-writes requires MERIDIAN_API_KEY (or MERIDIAN_KEY_A/B in codebase/.env)"
        )
    if args.simulate_failures and not args.enable_live:
        parser.error("--simulate-failures requires --live / --enable-writes")
    create_server(
        args.analyst,
        api_key=key,
        base_url=_valid_env_val(os.environ.get("MERIDIAN_BASE_URL"))
        or "http://localhost:3100/api/v1",
        simulate_failures=args.simulate_failures,
    ).run(transport="stdio", show_banner=False)
