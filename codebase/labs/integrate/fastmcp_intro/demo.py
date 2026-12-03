"""Launch the stdio server as each analyst and call it through real MCP."""

import argparse
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryFile
from textwrap import fill
from typing import AsyncIterator, TextIO
from uuid import uuid4

from fastmcp import Client
from fastmcp.client.transports import StdioTransport
from mcp.types import TextContent


def print_audit(server_log: TextIO) -> None:
    server_log.seek(0)
    audit_rows = []
    retry_heading = False
    for line in server_log:
        if line.startswith("{"):
            row = json.loads(line)
            if row.get("event") == "retry":
                if not retry_heading:
                    print("\n  Retry trace (collected from the server)")
                    retry_heading = True
                print(f"  Attempt {row['attempt']} failed: {row['reason']}")
                print(f"    Backoff {row['wait_seconds']:.2f}s, then retry")
            else:
                audit_rows.append(row)
        else:
            print(line, end="", file=sys.stderr)
    print("\n  Audit trail")
    print(f"  {'DECISION':<9} {'IDENTITY':<11} {'TOOL':<17} RESOURCE")
    for row in audit_rows:
        print(f"  {row['decision'].upper():<9} {row['acting_identity']:<11} "
              f"{row['action']:<17} {row['resource']}")


@asynccontextmanager
async def server_session(
    analyst: str, *, api_key: str | None = None,
    base_url: str = "http://localhost:3100/api/v1",
) -> AsyncIterator[Client]:
    """Run one stdio server and print its audit/trace when the session ends."""
    args = [str(Path(__file__).with_name("server.py")), "--analyst", analyst]
    env = {"FASTMCP_LOG_LEVEL": "CRITICAL"}
    if api_key:
        args.extend(["--enable-writes", "--simulate-failures"])
        env.update(MERIDIAN_API_KEY=api_key, MERIDIAN_BASE_URL=base_url)
    with TemporaryFile(mode="w+", encoding="utf-8") as server_log:
        transport = StdioTransport(
            command=sys.executable, args=args, env=env,
            log_file=server_log, keep_alive=False,
        )
        try:
            async with Client(transport, timeout=60) as client:
                yield client
        finally:
            print_audit(server_log)


async def check_dispute_access(client: Client, analyst: str) -> bool:
    print('\n  1. lookup_dispute("4417") -- Type-A dispute')
    dispute = await client.call_tool(
        "lookup_dispute", {"dispute_id": "4417"}, raise_on_error=False
    )
    if dispute.is_error:
        print("     DENIED")
        for block in dispute.content:
            if isinstance(block, TextContent):
                print(f"     {block.text}")
    else:
        print("     ALLOWED")
        for key, value in dispute.data.items():
            print(f"     {key:<14} {value}")

    print('\n  2. lookup_dispute("9999") -- missing dispute')
    missing = await client.call_tool(
        "lookup_dispute", {"dispute_id": "9999"}, raise_on_error=False
    )
    print("     DENIED" if missing.is_error else
          f"     UNEXPECTED SUCCESS: {missing.data}")
    for block in missing.content:
        if isinstance(block, TextContent):
            print(f"     {block.text}")

    if analyst == "a":
        return (not dispute.is_error and dispute.data["dispute_id"] == "4417"
                and missing.is_error)
    same_error = dispute.content == missing.content
    print("     Same denial as the out-of-scope dispute: "
          f"{'YES' if same_error else 'NO'}")
    return dispute.is_error and missing.is_error and same_error


async def check_shared_policy(client: Client) -> bool:
    print('\n  3. search_policy("credit") -- shared policy')
    policy = await client.call_tool("search_policy", {"query": "credit"})
    print(f"     ALLOWED | Matching policies: {len(policy.data)}")
    for text in policy.data:
        print(fill(text, width=76, initial_indent="     ", subsequent_indent="     "))
    return len(policy.data) == 1


async def analyst_demo(analyst: str) -> bool:
    print(f"\n{'=' * 76}")
    print(f"Analyst {analyst.upper()} | scope: type_{analyst}")
    print(f"{'=' * 76}", flush=True)
    async with server_session(analyst) as client:
        tools = await client.list_tools()
        print("  Tools:", ", ".join(tool.name for tool in tools))
        tools_ok = {tool.name for tool in tools} == {"lookup_dispute", "search_policy"}
        scope_ok = await check_dispute_access(client, analyst)
        policy_ok = await check_shared_policy(client)
        return tools_ok and scope_ok and policy_ok


async def write_demo(dispute_id: str) -> bool:
    key = os.environ.get("MERIDIAN_KEY_A") or os.environ.get("MERIDIAN_API_KEY")
    if not key:
        raise ValueError("--write-demo requires MERIDIAN_KEY_A or MERIDIAN_API_KEY")
    base_url = os.environ.get("MERIDIAN_BASE_URL", "http://localhost:3100/api/v1")
    print(f"\n{'=' * 76}\nSAFE-TO-RETRY WRITE | Real local Meridian API\n{'=' * 76}")
    print(f"  Destination: {base_url}")
    print("  SIMULATED: unavailable backend, then lost response after a real write.")
    print("  Tenacity: at most 4 attempts; backoff 0.25s, 0.50s, 1.00s.")
    request = {
        "dispute_id": dispute_id,
        "subject": "FastMCP safe-to-retry teaching example",
        "body": "Please review the evidence for this dispute.",
        "idem_key": f"fastmcp-{uuid4().hex}",
    }
    async with server_session("a", api_key=key, base_url=base_url) as client:
        first = await client.call_tool("create_ticket", request)
        print(f"\n  Recovered ticket: {first.data['ticket_id']}")
        print(f"  Recovery was an idempotent replay: {first.data['idempotent_replay']}")

        print("\n  Repeat the MCP call with the SAME idempotency key.")
        replay = await client.call_tool("create_ticket", request)
        same_ticket = first.data["ticket_id"] == replay.data["ticket_id"]
        print(f"  Returned ticket: {replay.data['ticket_id']}")
        print(f"  Same ticket: {'YES' if same_ticket else 'NO'}")
        print(f"  Replay confirmed: {replay.data['idempotent_replay']}")
        return (same_ticket and first.data["idempotent_replay"] is True
                and replay.data["idempotent_replay"] is True)


async def main(write: bool = False, dispute_id: str = "29") -> bool:
    print("\nMERIDIAN | FastMCP walkthrough")
    print("Real MCP over stdio. Local sample data. No keys required.")
    checks = []
    for analyst in ("a", "b"):
        checks.append(await analyst_demo(analyst))
    if write:
        checks.append(await write_demo(dispute_id))
    ok = all(checks)
    print(f"\n{'=' * 76}")
    print(
        ("PASS: scope, policy, backoff, and safe-to-retry writes."
         if write else "PASS: scope, safe denials, and shared policy.")
        if ok
        else "FAIL: one or more MCP checks did not match the expected outcome."
    )
    return ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write-demo", action="store_true",
                        help="Create one real local ticket with labelled retry failures.")
    parser.add_argument("--dispute", default="29",
                        help="Local Type-A dispute for the opt-in write (default: 29).")
    args = parser.parse_args()
    raise SystemExit(0 if asyncio.run(main(args.write_demo, args.dispute)) else 1)
