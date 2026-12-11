import asyncio
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import subprocess
import sys
from pathlib import Path
from threading import Thread

import pytest
from fastmcp import Client

from server import create_server


@pytest.mark.parametrize(
    ("analyst", "allowed_id", "denied_id"),
    [("a", "4417", "8120"), ("b", "8120", "4417")],
)
def test_scope_isolation_and_audit(analyst, allowed_id, denied_id, capsys):
    async def exercise():
        async with Client(create_server(analyst)) as client:
            allowed = await client.call_tool(
                "lookup_dispute", {"dispute_id": allowed_id}
            )
            denied = await client.call_tool(
                "lookup_dispute", {"dispute_id": denied_id}, raise_on_error=False
            )
            missing = await client.call_tool(
                "lookup_dispute", {"dispute_id": "9999"}, raise_on_error=False
            )
            assert allowed.data["dispute_id"] == allowed_id
            assert denied.is_error and missing.is_error
            assert denied.content == missing.content

    asyncio.run(exercise())
    rows = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("{")
    ]
    assert rows == [
        {
            "acting_identity": f"analyst_{analyst}",
            "scope": f"type_{analyst}",
            "action": "lookup_dispute",
            "resource": f"dispute/{resource}",
            "decision": decision,
        }
        for resource, decision in [
            (allowed_id, "allow"), (denied_id, "deny"), ("9999", "deny")
        ]
    ]


def test_tools_do_not_accept_identity_and_policy_search_is_audited(capsys):
    async def exercise():
        async with Client(create_server("b")) as client:
            catalog = await client.list_tools_mcp()
            schemas = {
                tool.name: set(tool.input_schema["properties"])
                for tool in catalog.tools
            }
            assert schemas == {
                "lookup_dispute": {"dispute_id"},
                "search_policy": {"query"},
            }
            policy = await client.call_tool("search_policy", {"query": "CREDIT"})
            no_matches = await client.call_tool(
                "search_policy", {"query": "nonexistent policy"}
            )
            assert len(policy.data) == 1
            assert "credit" in policy.data[0].lower()
            assert no_matches.data == []

    asyncio.run(exercise())
    rows = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith("{")
    ]
    assert [(row["action"], row["decision"]) for row in rows] == [
        ("search_policy", "allow"), ("search_policy", "allow")
    ]
    assert all(row["acting_identity"] == "analyst_b" for row in rows)


def test_unknown_analyst_fails_closed():
    with pytest.raises(ValueError, match="analyst"):
        create_server("admin")


def test_demo_uses_stdio_and_exits_successfully():
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("demo.py"))],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "PASS" in result.stdout
    assert "Analyst A | scope: type_a" in result.stdout
    assert "Analyst B | scope: type_b" in result.stdout
    assert "NORTHGATE DIGITAL" in result.stdout
    assert "Access denied" in result.stdout
    assert "Audit trail" in result.stdout
    assert "analyst_a" in result.stdout and "analyst_b" in result.stdout
    assert "dispute/4417" in result.stdout and "dispute/9999" in result.stdout
    assert "policy?q=credit" in result.stdout
    assert "{'dispute_id':" not in result.stdout
    assert '{"acting_identity":' not in result.stdout + result.stderr
    assert result.stderr == ""


def test_demo_surfaces_unexpected_server_diagnostics(capsys):
    from io import StringIO

    from demo import print_audit

    print_audit(StringIO("Backend connection failed\n"))
    assert "Backend connection failed" in capsys.readouterr().err


@pytest.fixture
def meridian_api():
    state = {"requests": [], "tickets": {}, "status": 201, "learner": "demo"}

    class Handler(BaseHTTPRequestHandler):
        def respond(self, status, body):
            payload = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            from urllib.parse import parse_qs, urlsplit

            parsed = urlsplit(self.path)
            qs = parse_qs(parsed.query)
            state["gets"] = state.get("gets", [])
            state["gets"].append((parsed.path, qs, self.headers.get("Authorization")))

            if parsed.path == "/api/v1/me":
                self.respond(200, {"scope": "type_a", "learnerId": state["learner"]})
            elif parsed.path == "/api/v1/disputes":
                self.respond(200, {
                    "disputes": [{"dispute_id": "29", "dispute_type": "A", "sla_breached": True}],
                    "count": 1,
                    "scope": "type_a",
                })
            elif parsed.path == "/api/v1/disputes/29":
                self.respond(200, {
                    "dispute": {"dispute_id": "29", "dispute_type": "A", "reason_code": "11.2"}
                })
            elif parsed.path == "/api/v1/disputes/1":
                self.respond(403, {"error": {"code": "forbidden_scope", "message": "Out of scope"}})
            elif parsed.path == "/api/v1/disputes/9999":
                self.respond(404, {"error": {"code": "not_found", "message": "Not found"}})
            elif parsed.path == "/api/v1/disputes/29/evidence":
                self.respond(200, {
                    "dispute_id": "29",
                    "evidence": [{"evidence_id": "501", "source_system": "card_network", "kind": "chargeback"}],
                    "count": 1,
                })
            elif parsed.path == "/api/v1/disputes/1/evidence":
                self.respond(403, {"error": {"code": "forbidden_scope", "message": "Out of scope"}})
            elif parsed.path == "/api/v1/customers/42":
                self.respond(200, {
                    "customer": {"customer_id": "42", "full_name": "Karen Peterson"},
                    "accounts": [{"account_id": "9", "account_type": "checking"}],
                    "recent_transactions": [{"transaction_id": "700", "amount_cents": 3536}],
                    "disputes": [{"dispute_id": "29", "dispute_type": "A"}],
                })
            elif parsed.path == "/api/v1/transactions":
                self.respond(200, {
                    "transactions": [{"transaction_id": "700", "account_id": qs.get("accountId", [""])[0], "amount_cents": 3536}],
                    "count": 1,
                })
            elif parsed.path == "/api/v1/policies":
                q = qs.get("q", [""])[0].lower()
                if q == "regulation e provisional":
                    self.respond(200, {"chunks": [], "count": 0})
                elif "provisional" in q or "credit" in q:
                    self.respond(200, {
                        "chunks": [{"chunk_id": "10", "section": "Eligibility", "content": "Provisional credit within 10 business days."}],
                        "count": 1,
                    })
                else:
                    self.respond(200, {"chunks": [], "count": 0})
            else:
                self.respond(404, {"error": {"code": "not_found", "message": "Unknown route"}})

        def do_POST(self):
            assert self.path == "/api/v1/disputes/29/tickets"
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            key = self.headers.get("Idempotency-Key")
            state["requests"].append((key, body, self.headers.get("Authorization")))
            if state["status"] != 201:
                self.respond(state["status"], {
                    "error": {"code": "test_failure", "message": "Test failure"}
                })
                return
            replay = key in state["tickets"]
            if not replay:
                state["tickets"][key] = {
                    "ticket_id": str(9000 + len(state["tickets"])),
                    "subject": body["subject"],
                }
            self.respond(200 if replay else 201, {
                "ticket": state["tickets"][key], "idempotent_replay": replay
            })

        def log_message(self, format, *args):
            pass

    http = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=http.serve_forever)
    thread.start()
    try:
        yield f"http://127.0.0.1:{http.server_port}/api/v1", state
    finally:
        http.shutdown()
        http.server_close()
        thread.join()


WRITE = {
    "dispute_id": "29", "subject": "Review requested",
    "body": "Please review the evidence.", "idem_key": "test-write-1",
}


def test_write_recovers_lost_response_and_replays_same_ticket(meridian_api, capsys):
    url, state = meridian_api

    async def exercise():
        server = create_server("a", api_key="test-key", base_url=url,
                               simulate_failures=True)
        async with Client(server) as client:
            first = await client.call_tool("create_ticket", WRITE)
            replay = await client.call_tool("create_ticket", WRITE)
            assert first.data["ticket_id"] == replay.data["ticket_id"]
            assert first.data["idempotent_replay"] is True
            assert replay.data["idempotent_replay"] is True

    asyncio.run(exercise())
    assert len(state["tickets"]) == 1
    assert len(state["requests"]) == 3
    assert all(request == ("test-write-1", {
        "channel": "chat", "subject": "Review requested",
        "body": "Please review the evidence.",
    }, "Bearer test-key") for request in state["requests"])
    rows = [json.loads(line) for line in capsys.readouterr().err.splitlines()
            if line.startswith("{")]
    retries = [row for row in rows if row.get("event") == "retry"]
    assert [row["wait_seconds"] for row in retries] == [0.25, 0.5]
    assert all("SIMULATED" in row["reason"] for row in retries)


@pytest.mark.parametrize(("status", "attempts"), [(400, 1), (401, 1), (403, 1), (503, 4)])
def test_write_retries_only_transient_errors_and_stops(meridian_api, status, attempts):
    url, state = meridian_api
    state["status"] = status

    async def exercise():
        async with Client(create_server("a", api_key="test-key", base_url=url)) as client:
            result = await client.call_tool("create_ticket", WRITE, raise_on_error=False)
            assert result.is_error
            assert any(str(status) in block.text for block in result.content
                       if hasattr(block, "text"))

    asyncio.run(exercise())
    assert len(state["requests"]) == attempts
    assert not state["tickets"]


def test_write_requires_idempotency_capable_identity(meridian_api):
    url, state = meridian_api
    state["learner"] = None

    async def exercise():
        async with Client(create_server("a", api_key="test-key", base_url=url)) as client:
            result = await client.call_tool("create_ticket", WRITE, raise_on_error=False)
            assert result.is_error

    asyncio.run(exercise())
    assert not state["requests"]


def test_write_rejects_hosted_destination():
    with pytest.raises(ValueError, match="localhost"):
        create_server("a", api_key="test-key", base_url="https://example.com/api/v1")


def test_write_demo_uses_stdio_and_prints_retry_trace(meridian_api):
    url, state = meridian_api
    result = subprocess.run(
        [sys.executable, str(Path(__file__).with_name("demo.py")), "--write-demo"],
        env={**os.environ, "MERIDIAN_KEY_A": "test-key", "MERIDIAN_BASE_URL": url},
        capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "SIMULATED" in result.stdout
    assert "0.25s" in result.stdout and "0.50s" in result.stdout
    assert "Same ticket: YES" in result.stdout
    assert "Retry trace" in result.stdout
    assert "test-key" not in result.stdout + result.stderr
    assert len(state["tickets"]) == 1


def test_live_mode_exposes_all_seven_meridian_tools_and_enforces_uniform_denials(meridian_api, capsys):
    url, state = meridian_api

    async def exercise():
        server = create_server("a", api_key="test-key", base_url=url)
        async with Client(server) as client:
            tool_names = {t.name for t in await client.list_tools()}
            assert tool_names == {
                "lookup_dispute",
                "search_policy",
                "list_disputes",
                "get_dispute_evidence",
                "get_customer_360",
                "list_transactions",
                "create_ticket",
            }

            # 1. Live lookup_dispute: allowed vs 403 out-of-scope vs 404 missing -> uniform denial
            allowed = await client.call_tool("lookup_dispute", {"dispute_id": "29"})
            assert allowed.data["dispute_id"] == "29"
            assert allowed.data["reason_code"] == "11.2"

            denied = await client.call_tool("lookup_dispute", {"dispute_id": "1"}, raise_on_error=False)
            missing = await client.call_tool("lookup_dispute", {"dispute_id": "9999"}, raise_on_error=False)
            assert denied.is_error and missing.is_error
            assert denied.content == missing.content

            # 2. Live search_policy with multi-word keyword fallback
            policies = await client.call_tool("search_policy", {"query": "Regulation E provisional"})
            assert len(policies.data) == 1
            assert "[chunk 10]" in policies.data[0]

            # 3. Live list_disputes with filters
            queue = await client.call_tool("list_disputes", {"status": "investigating", "breached_only": True, "limit": 5})
            assert queue.data["count"] == 1
            assert queue.data["disputes"][0]["dispute_id"] == "29"

            # 4. Live get_dispute_evidence (allowed + 403 uniform denial)
            ev = await client.call_tool("get_dispute_evidence", {"dispute_id": "29"})
            assert ev.data["count"] == 1
            ev_denied = await client.call_tool("get_dispute_evidence", {"dispute_id": "1"}, raise_on_error=False)
            assert ev_denied.is_error

            # 5. Live get_customer_360
            c360 = await client.call_tool("get_customer_360", {"customer_id": "42"})
            assert c360.data["customer"]["full_name"] == "Karen Peterson"

            # 6. Live list_transactions
            txns = await client.call_tool("list_transactions", {"account_id": "9", "limit": 10})
            assert txns.data["count"] == 1
            assert txns.data["transactions"][0]["account_id"] == "9"

            # 7. Reject non-numeric path traversal IDs before hitting HTTP
            bad_id = await client.call_tool("lookup_dispute", {"dispute_id": "../me"}, raise_on_error=False)
            assert bad_id.is_error

    asyncio.run(exercise())
    rows = [json.loads(ln) for ln in capsys.readouterr().err.splitlines() if ln.startswith("{")]
    decisions = {(r["action"], r["resource"], r["decision"]) for r in rows if "action" in r}
    assert ("lookup_dispute", "dispute/29", "allow") in decisions
    assert ("lookup_dispute", "dispute/1", "deny") in decisions
    assert ("get_dispute_evidence", "dispute/1/evidence", "deny") in decisions
    assert ("get_customer_360", "customer/42", "allow") in decisions
    assert ("list_transactions", "account/9/transactions", "allow") in decisions


def test_resolve_live_api_key_prefers_env_then_local_dotenv(tmp_path, monkeypatch):
    from server import resolve_live_api_key

    dotenv = tmp_path / ".env"
    dotenv.write_text('MERIDIAN_KEY_A="mrdn_dotenv_a"\nexport MERIDIAN_KEY_B=mrdn_dotenv_b\n')

    # Unexpanded ${...} or empty MERIDIAN_API_KEY falls back to analyst-scoped env or dotenv
    monkeypatch.setenv("MERIDIAN_API_KEY", "${MERIDIAN_KEY_A:-}")
    monkeypatch.delenv("MERIDIAN_KEY_A", raising=False)
    monkeypatch.delenv("MERIDIAN_KEY_B", raising=False)
    assert resolve_live_api_key("a", env_files=(dotenv,)) == "mrdn_dotenv_a"
    assert resolve_live_api_key("b", env_files=(dotenv,)) == "mrdn_dotenv_b"

    # Analyst-specific env var wins over dotenv
    monkeypatch.setenv("MERIDIAN_KEY_A", "mrdn_env_a")
    assert resolve_live_api_key("a", env_files=(dotenv,)) == "mrdn_env_a"

    # Explicit MERIDIAN_API_KEY wins over everything
    monkeypatch.setenv("MERIDIAN_API_KEY", "mrdn_explicit")
    assert resolve_live_api_key("a", env_files=(dotenv,)) == "mrdn_explicit"


def test_create_server_defaults_without_explicit_analyst():
    async def check():
        async with Client(create_server()) as client:
            tools = {t.name for t in await client.list_tools()}
            assert tools == {"lookup_dispute", "search_policy"}
            res = await client.call_tool("lookup_dispute", {"dispute_id": "4417"})
            assert res.data["merchant"] == "NORTHGATE DIGITAL"

    asyncio.run(check())


def test_windows_bad_stderr_descriptor_does_not_break_tools(meridian_api, monkeypatch):
    """Reproduces Windows CREATE_NO_WINDOW + inherited console stderr ([Errno 9] Bad file descriptor)."""
    import errno
    url, _state = meridian_api

    class BrokenWindowsStderr:
        def write(self, _s: str) -> int:
            raise OSError(errno.EBADF, "Bad file descriptor")

        def flush(self) -> None:
            raise OSError(errno.EBADF, "Bad file descriptor")

    monkeypatch.setattr(sys, "stderr", BrokenWindowsStderr())

    server = create_server("a", api_key="test-key", base_url=url, simulate_failures=True)

    async def exercise():
        async with Client(server) as client:
            listed = await client.call_tool("list_disputes", {"breached_only": True, "limit": 5})
            assert listed.data["count"] == 1
            ticket = await client.call_tool(
                "create_ticket",
                {"dispute_id": "29", "subject": "S", "body": "B", "idem_key": "win-1"},
            )
            assert ticket.data["idempotent_replay"] is True

    asyncio.run(exercise())



