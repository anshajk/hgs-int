# Day 9 — Enterprise Integration with MCP

**Plain-words key:** *MCP (Model Context Protocol)* = a standard plug shape — build a tool
server once, and any MCP host (VS Code GitHub Copilot, OpenAI Agents SDK, Claude Code) can
discover and call its tools without custom glue. *Idempotent / idempotency key* = safe to
retry — sending the same write twice returns the original ticket instead of creating a
duplicate. *Backoff* = waiting progressively longer (`0.25s`, `0.50s`, `1.0s`) before
retrying a transient `503` or timeout. *Circuit breaker* = short-circuiting a failing
downstream service to a safe fallback instead of hanging every request.

**Milestone produced:** **M3 — Enterprise-integrated via MCP.**
**Marquee demo:** [`fastmcp_intro/`](fastmcp_intro/README.md) — one FastMCP server
([`server.py`](fastmcp_intro/server.py)) exposing **7 live Meridian `/api/v1` tools** with
Tenacity retry + `Idempotency-Key` writes and `stderr` JSON audit rows, plugged unchanged
into **VS Code GitHub Copilot** ([`.mcp.json`](../../../.mcp.json)) and a **Gradio + OpenAI
Agents SDK** web app ([`chat_ui.py`](fastmcp_intro/chat_ui.py)).

> Story: last week's pilot user said *"articulate and useless — it can't see our tickets,
> it can't see the core banking ledger, and when Slack or the ticket API hiccups, it either
> crashes or double-files."* On Day 9 you wire the agent into real enterprise systems
> through **one resilient MCP door**.

---

## 0. Run the 4 MCP Rungs (from `$0` Offline to Live Hosts)

Full walkthrough details live in [`fastmcp_intro/README.md`](fastmcp_intro/README.md) and
visual architecture diagrams in
[`fastmcp_intro/mcp-architecture-and-request-flow.excalidraw`](fastmcp_intro/mcp-architecture-and-request-flow.excalidraw).

### Rung 1 — `$0` Offline MCP Walkthrough (Zero Keys, Zero Network)

**With `uv`:**

```bash
cd "$(git rev-parse --show-toplevel)"/codebase/labs/integrate/fastmcp_intro
uv sync
uv run --offline python demo.py        # or: cd codebase && make mcp
```

**Or with `pip` + `venv`:**

```bash
cd "$(git rev-parse --show-toplevel)"
python3 -m venv .venv && source .venv/bin/activate
pip install "fastmcp==4.2.6" "httpx>=0.28,<1" "tenacity>=9,<10" "boto3>=1.43,<2" "pytest>=8,<10"
cd codebase/labs/integrate/fastmcp_intro
python demo.py                         # or: cd codebase && make mcp
```

Spawns `server.py` over real MCP stdio (`initialize` → `tools/list` → `tools/call`) against
in-memory fixtures and prints structured JSON audit logs emitted on `stderr`.

### Rung 2 — Resilient Enterprise Writes: Tenacity Backoff + Idempotency (`localhost:3100`)

With local Postgres + Meridian running (`cd codebase && make up && make web`) and keys saved in `codebase/.env`:

```bash
cd "$(git rev-parse --show-toplevel)"/codebase
set -a && source .env && set +a

# Works with either uv or root .venv (pip):
make mcp-live

# Or directly from codebase/labs/integrate/fastmcp_intro:
uv run --offline python demo.py --write-demo --dispute 29        # uv
../../../../.venv/bin/python demo.py --write-demo --dispute 29   # pip (.venv)
```

Simulates a `503` before the POST (`0.25s` backoff) and a lost HTTP response *after*
Meridian accepts the ticket (`0.50s` backoff), proving `Idempotency-Key` replays the
original ticket (`replayed: true`) instead of creating duplicates.

### Rung 3 — Connect VS Code GitHub Copilot (`.mcp.json`, All 7 Live Tools)

Workspace-root [`.mcp.json`](../../../.mcp.json) registers the **`meridian`** MCP server
(`server.py --live`) for VS Code's Copilot harness and Copilot CLI (auto-resolving
`MERIDIAN_API_KEY` from gitignored `codebase/.env` so zero credentials sit in git).

Open **Chat: Open Customizations → MCP Servers**, confirm **`meridian`** is enabled, and ask
Copilot in a new chat:
- *"List the top 5 Reg-E breached disputes in the queue."*
- *"Investigate dispute 29: pull dispute details, evidence, Customer 360 (`1986`), recent transactions (`7419`), and matching Reg E policy."*
- *"Create an investigation ticket on dispute 29 with idempotency key `copilot-29-v1`."*

### Rung 4 — Connect a Custom Agent App: Gradio + OpenAI Agents SDK (`chat_ui.py`)

Plug the **exact same unmodified `server.py`** into your own OpenAI Agents SDK app via
`MCPServerStdio` + `SQLiteSession`:

```bash
cd "$(git rev-parse --show-toplevel)"
# Install once (with pip or uv pip):
.venv/bin/pip install "openai-agents[litellm]" gradio        # or: uv pip install --python .venv/bin/python "openai-agents[litellm]" gradio

.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py --mock   # $0 offline
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py          # live Bedrock + :3100
```

Open **`http://127.0.0.1:7860`** to run multi-tool investigations in the browser and expand
`🔧 MCP · <tool>` cards (with full traces exported to Arize Phoenix on `:6006` if running).

---

## Part I — The FastMCP Server (`fastmcp_intro/server.py` + `meridian_api.py`)

`@mcp.tool` turns ordinary typed Python functions into discoverable MCP tools (JSON Schema
generation, argument validation, routing, and `ToolError` serialization). Without `--live`,
`server.py` exposes a 2-tool `$0` fixture floor (`lookup_dispute`, `search_policy`). With
`--live`, it exposes **all 7 Meridian `/api/v1` tools**:

| Tool | Meridian Endpoint | Integration Behavior |
|---|---|---|
| `list_disputes(status, breached_only, limit)` | `GET /api/v1/disputes` | Queue discovery filtered by status or Reg-E breach |
| `lookup_dispute(dispute_id)` | `GET /api/v1/disputes/{id}` | Full dispute record with numeric ID validation + `stderr` audit |
| `get_dispute_evidence(dispute_id)` | `GET /api/v1/disputes/{id}/evidence` | Card network, core banking, and CRM evidence artifacts |
| `get_customer_360(customer_id)` | `GET /api/v1/customers/{id}` | Customer profile, accounts, recent txns, and linked disputes |
| `list_transactions(account_id, limit)` | `GET /api/v1/transactions` | Recent ledger entries (e.g., `account_id="7419"` for dispute `29`) |
| `search_policy(query)` | `GET /api/v1/policies?q=…` | Live Regulation E policy chunks with multi-word keyword fallback |
| `create_ticket(dispute_id, subject, body, idem_key)` | `POST /api/v1/disputes/{id}/tickets` | Tenacity `@retry` on 502/503/504/timeouts + `Idempotency-Key` deduplication |

*(Note: API keys stay configured on the MCP server side — tool arguments never carry credentials.)*

---

## Part II — Second Enterprise System + Failure Handling: Slack

Real enterprise integrations fail in predictable ways. [`slack_integration_demo.py`](slack_integration_demo.py)
and [`meridian_slack_mcp.py`](meridian_slack_mcp.py) wire Slack escalations (`#meridian-oncall`)
as an MCP tool (`notify_slack`) and test all five production failure modes:

```bash
cd "$(git rev-parse --show-toplevel)"/codebase/labs/integrate
python3 slack_integration_demo.py            # offline: all 5 failure simulations ($0)
python3 meridian_slack_mcp.py --selftest     # drives initialize → tools/list → tools/call → dedupe
```

| Problem (injected) | What you see in prod | How the MCP layer handles it |
|---|---|---|
| `rate_limit` | Slack returns HTTP 429 | Exponential **backoff + retry** |
| `expired_webhook` | `404` / `invalid_token` (rotated secret) | **Graceful fallback** → Ops Console ticket (escalation never lost) |
| `timeout` | Downstream request hangs | Per-call timeout → **circuit breaker** opens → short-circuit to fallback |
| `duplicate` | Agent retries the step | **Idempotency key** → on-call paged once, not twice |
| `schema_drift` | Downstream changes a response field | **Defensive parse** → structured warning, never a raw crash |

To post a live escalation card into your own Slack workspace (~5 min), follow
**[`SLACK_LIVE_SETUP.md`](SLACK_LIVE_SETUP.md)**. For AWS-hosted MCP deployment, see
**[`fastmcp_intro/agentcore/README.md`](fastmcp_intro/agentcore/README.md)** and
**[`agentcore_gateway/README.md`](agentcore_gateway/README.md)**.

---

## Definition of Done (Day 9 / M3)
- [ ] Agent queries enterprise data and writes tickets **through an MCP server** bridging ≥ 2 systems (e.g., Meridian `/api/v1`, policy store, Slack).
- [ ] Writes are **safe to retry** (`Idempotency-Key` + bounded retry/backoff on transient 5xx/timeouts), and every tool call emits a structured audit log.
- [ ] The **same MCP server** runs unchanged across at least two hosts (e.g., CLI / VS Code Copilot + your Agents SDK app).

**Stretch:** Wire a live Slack workspace (`SLACK_LIVE_SETUP.md`), add webhook-driven ticket updates, or deploy the MCP container to AgentCore Runtime (`fastmcp_intro/agentcore/README.md`).
