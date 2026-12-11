# Lab — The Meridian MCP Server + RBAC + the Two-Analyst Test

**Plain-words key (terms used throughout this folder):** *MCP* = a standard plug shape —
build the tool once, any agent can use it. *RBAC* = access rules by role: who may see
what. *Idempotent / idempotency key* = safe to retry — the same request twice creates
ONE ticket, not two. *OBO (on-behalf-of)* = the agent borrows the signed-in analyst's
permissions, acting on their behalf. *IdP* = the company's login system (Okta, Keycloak,
AWS's IAM Identity Center). *Webhook* = the other system calls YOU when something
happens. *Circuit breaker* = stop calling a failing system for a while instead of
hammering it. *Enumeration* = probing ids one by one to learn which exist.

**Milestone produced:** **M3 — Integrated & access-controlled.**
**Marquee demo:** [`fastmcp_intro/`](fastmcp_intro/README.md) — a runnable FastMCP server
([`server.py`](fastmcp_intro/server.py)) with per-analyst scope enforcement, uniform
anti-enumeration denials, `stderr` JSON audit rows, Tenacity retry + `Idempotency-Key`
writes, **7 live Meridian `/api/v1` tools**, workspace [`.mcp.json`](../../../.mcp.json) for
VS Code GitHub Copilot, and a conversational Gradio + OpenAI Agents SDK UI
([`chat_ui.py`](fastmcp_intro/chat_ui.py)).

> Story: last week's pilot user said *"articulate and useless — it can't see our tickets, it
> can't see the core system, and it has no idea who's asking."* Today you give the agent
> senses (the MCP door) and a badge (identity + RBAC).

**How this lab works:** in class you *watch* the instructor build and demo the MCP door
across two hosts (VS Code Copilot + a custom OpenAI Agents SDK Gradio chatbot) and answer
predict-then-verify drills. You build M3 in your own fork:
fork + clone → `cd codebase && make verify` → run `cd codebase && make mcp` → extend into your M3.

**In-class activities (instructor-run, all-cohort, no code):**
- **Design the scope matrix** (~8 min, Block 3): an insurance client, 5 roles × 6
  resources; learners fill who-may-see-what in chat; model answer + the two traps.
- **Break the door** (~8 min, Block 3): six attack attempts; learners predict
  stopped-or-not and which layer; the demos in this folder verify every prediction on
  screen.

---

## 0. Run the 4 Rungs (from `$0` Offline to Live Hosts)

Full step-by-step details live in [`fastmcp_intro/README.md`](fastmcp_intro/README.md) and
architecture diagrams in
[`fastmcp_intro/mcp-architecture-and-request-flow.excalidraw`](fastmcp_intro/mcp-architecture-and-request-flow.excalidraw).

### Rung 1 — `$0` Offline Two-Analyst RBAC Proof (Zero Keys, Zero Network)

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

Proves over real MCP stdio (`initialize` → `tools/list` → `tools/call`):
1. **Two-analyst scope check:** `lookup_dispute("4417")` succeeds for `analyst_a` (`type_a`) and fails for `analyst_b` (`type_b`).
2. **Anti-enumeration:** missing `9999` and out-of-scope `4417` return the **exact same** `Access denied` error.
3. **Shared policy + audit:** both analysts read `search_policy("credit")`, and every allow/deny decision writes structured JSON to `stderr`.

### Rung 2 — Safe-to-Retry Writes + Tenacity Backoff (`localhost:3100`)

With local Postgres + Meridian running (`cd codebase && make up && make web`) and keys saved in `codebase/.env`:

```bash
cd "$(git rev-parse --show-toplevel)"/codebase
set -a && source .env && set +a

# Works with either uv or root .venv (pip):
make mcp-live

# Or directly from codebase/labs/integrate/fastmcp_intro:
uv run --offline python demo.py --write-demo --dispute 29   # uv
../../../../.venv/bin/python demo.py --write-demo --dispute 29  # pip (.venv)
```

Simulates a `503` before the POST (`0.25s` backoff) and a lost response *after* Meridian
accepts the ticket (`0.50s` backoff), proving `Idempotency-Key` replays the original
ticket instead of creating duplicates.

### Rung 3 — VS Code GitHub Copilot Host (`.mcp.json`, All 7 Live Tools)

Workspace-root [`.mcp.json`](../../../.mcp.json) registers **`meridianAnalystA`**
(`--analyst a --live`) and **`meridianAnalystB`** (`--analyst b --live`) for VS Code's
Copilot harness and Copilot CLI (auto-resolving `MERIDIAN_KEY_A` / `MERIDIAN_KEY_B` from
gitignored `codebase/.env` so zero secrets sit in git).

Open **Chat: Open Customizations → MCP Servers**, enable `meridianAnalystA`, and ask Copilot
to triage breached disputes, pull Dispute `29` + Evidence + Customer 360 (`1986`) +
Transactions (`7419`) + Reg E policy, or verify `Access denied` on Type-B Dispute `1`.

### Rung 4 — Custom Agent Host: Gradio + OpenAI Agents SDK (`chat_ui.py`)

Plug the **exact same unmodified `server.py`** into your own OpenAI Agents SDK app via
`MCPServerStdio` + `SQLiteSession` (uses the root `.venv` via `pip` or `uv pip`):

```bash
cd "$(git rev-parse --show-toplevel)"
# Install once (with pip or uv pip):
.venv/bin/pip install "openai-agents[litellm]" gradio        # or: uv pip install --python .venv/bin/python "openai-agents[litellm]" gradio

.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py --mock   # $0 offline
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py          # live Bedrock + :3100
```

Open **`http://127.0.0.1:7860`** to switch between **Analyst A** and **Analyst B** live in
the browser and inspect collapsible `🔧 MCP · <tool>` cards (plus traces in Arize Phoenix on `:6006`).

---

## Lab I — The FastMCP Server (`fastmcp_intro/server.py` + `meridian_api.py`)

Without `--live`, `server.py` exposes the 2-tool `$0` fixture floor (`lookup_dispute`,
`search_policy`). With `--live`, it exposes **all 7 Meridian `/api/v1` tools**:

| Tool | Endpoint | Governance & Resilience |
|---|---|---|
| `list_disputes(status, breached_only, limit)` | `GET /api/v1/disputes` | Filtered to the startup analyst's scope (`type_a` or `type_b`) |
| `lookup_dispute(dispute_id)` | `GET /api/v1/disputes/{id}` | Uniform `Access denied` on `403` and `404` (anti-enumeration) + audited |
| `get_dispute_evidence(dispute_id)` | `GET /api/v1/disputes/{id}/evidence` | Card network, core banking, and CRM artifacts; uniform `Access denied` |
| `get_customer_360(customer_id)` | `GET /api/v1/customers/{id}` | Customer profile, accounts, recent txns, and scope-filtered disputes |
| `list_transactions(account_id, limit)` | `GET /api/v1/transactions` | Recent ledger entries for a numeric `account_id` (e.g., `7419` for dispute `29`) |
| `search_policy(query)` | `GET /api/v1/policies?q=…` | Unscoped read with multi-word keyword fallback, still audited |
| `create_ticket(dispute_id, subject, body, idem_key)` | `POST /api/v1/disputes/{id}/tickets` | Verifies `/me` (`scope` + `learnerId`), Tenacity `@retry` on 502/503/504 + `Idempotency-Key` |

**Principle (the topology decision made real):** the agent calls only this one governed door. RBAC is enforced
in the **deterministic** MCP layer and Meridian API — *never* in the LLM prompt.

---

## Lab II — Identity & RBAC

1. **The borrow — OAuth2 on-behalf-of (OBO):** the analyst signs in at the company's
   login system (IAM Identity Center, Okta, Keycloak); the agent acts on their behalf, no
   standing admin access (RFC 8693).
2. **Agent identity:** "who is the agent acting as?" — managed form: AgentCore Identity /
   Runtime ([`fastmcp_intro/agentcore/`](fastmcp_intro/agentcore/README.md) &
   [`agentcore_gateway/`](agentcore_gateway/README.md)); Meridian simulates it locally with
   scoped per-analyst API keys (`MERIDIAN_KEY_A` / `MERIDIAN_KEY_B`).
3. **Scope enforcement in the MCP + API layers:** `type_a` → only Type-A records; model tool
   arguments never carry identity or scope.
4. **Audit:** every call writes `{acting_identity, scope, action, resource, decision}` to `stderr`.

### The two-analyst test (the centerpiece — instructor-run, you predict)
The identical question under two differently-scoped accounts → different,
correctly-filtered answers **and** matching audit entries:
```bash
cd "$(git rev-parse --show-toplevel)"/codebase/labs/integrate/fastmcp_intro

# With uv:
uv run --offline python demo.py                       # $0 offline: 4417 (Type A) vs 8120 (Type B)
uv run --offline python demo.py --write-demo          # live :3100: dispute 29 + idempotent replay

# Or with pip (root .venv activated):
python demo.py
python demo.py --write-demo
```
- ✅ **Drill 5 (predict → verify):** call analyst B's answer in chat before the run; the
  `PASS: scope, safe denials, and shared policy.` line settles it. At home: your M3 must
  prove two-analyst isolation + audit in your own build.
- **Poll:** *Where should the filter live — agent, MCP, or system of record?* (Answer:
  defense in depth across MCP and the system of record; prompts are advisory, never security boundaries.)

---

## Lab III — a real integration through the door: Slack (in class 3:05–3:12, watched)

The pilot user wanted the agent to *do* something when it escalates, not just
write a row. So wire ONE high-impact, free integration: when the agent hands a
hard dispute to a human, it **pings the on-call analyst in Slack** — through the
same governed MCP door, scope-checked and audited like every other tool.

```bash
python3 slack_integration_demo.py            # mock: RBAC + all 5 failure simulations
python3 slack_integration_demo.py --simulate rate_limit
```

The whole point is the second lesson: **real integrations fail, and you design
for that.** The demo injects the failures you actually hit in production and
shows the handling pattern for each:

| Problem (injected) | What you'd see in prod | How the door handles it |
|---|---|---|
| `rate_limit` | Slack returns HTTP 429 | exponential **backoff + retry** |
| `expired_webhook` | 404 invalid_token (rotated cred) | **graceful fallback** → Ops Console ticket (escalation never lost) |
| `timeout` | the request hangs | per-call timeout → **circuit breaker** opens → short-circuit to fallback |
| `duplicate` | the agent retries the whole step | **idempotency key** → on-call paged once, not twice |
| `schema_drift` | Slack changes a response field | **defensive parse** → flag, don't crash |

Plus RBAC: a `type_b` analyst trying to escalate a Type-A dispute is **denied at
the door** with an audit row — Slack is never even called. All of this hardening
lives in the **deterministic integration layer**, never in the model.

### The same tool over real MCP — `meridian_slack_mcp.py`

Slack isn't only reachable from our script: `notify_slack` is exposed by a
**spec-compliant MCP server** (JSON-RPC over stdio, ~150 lines of stdlib), so any
MCP client — Claude Code, Claude Desktop, an IDE — can escalate through the
governed door. Identity is *server-side* config, so the model cannot pass someone
else's badge.

```bash
python3 meridian_slack_mcp.py --selftest     # drives initialize → tools/list → tools/call → dedupe → deny
claude mcp add meridian-slack -- python3 $PWD/meridian_slack_mcp.py
```

Contrast beat for class: the off-the-shelf `@modelcontextprotocol/server-slack`
wires Slack to an agent in five minutes with **no** Meridian scope check, audit
row, or idempotency — fine on a laptop, indefensible in the bank's review.

**Run it for real (~5 min):** full owner setup, the app manifest, the three
integration rungs, and the five dated demo screenshots are in
**[`SLACK_LIVE_SETUP.md`](SLACK_LIVE_SETUP.md)**.

```bash
set -a; source .env; set +a                  # SLACK_BOT_TOKEN + SLACK_CHANNEL_ID (git-ignored)
python3 slack_integration_demo.py --real     # a real escalation card lands in #meridian-oncall
python3 meridian_slack_mcp.py --selftest     # same, through the MCP protocol
```

**Verified live 2026-07-30** (workspace `example-workspace`, channel `#meridian-oncall`,
bot `meridian-escalations`): card delivered, replay deduped, Type-B→Type-A
escalation denied with an audit row, and the card's button walked
Slack → portal login → dispute 29 → **Linked tickets (23)**. Verbatim log:
`logs/slack_live_2026-07-30.txt`; screenshots: `codebase/docs/screenshots/slack/`.

- ✅ **At-home stretch evidence:** the `PROBLEM: … → HANDLED: …` summary from your own
  run, or a screenshot of the escalation card in your own free Slack workspace.

---

## Definition of done (M3 floor)
- [ ] Agent answers dispute queries **through the MCP server** bridging ≥2 systems.
- [ ] Per-user RBAC enforced + audit logging.
- [ ] **The two-analyst test passes in your own deployment** (different answers + matching audit).

**Stretch:** a third backend; webhook-driven ticket updates; deny-by-default with explicit grants.
Build it in your fork of this repo.

> Cliffhanger → next: "During user-acceptance testing on staging, a crafted document planted
> in the policy store injected instructions into the agent. Two failures, one evening:
> (1) the agent pulled another customer's data into a draft customer email — the output
> tripwire caught the draft before send; the retrieval layer never flagged it; (2) the agent
> asserted a confidently wrong Reg E deadline — 45 business days instead of 10 — and no gate
> flagged it at all. Compliance's memo, forwarded by the CISO: 'Prove this can't happen in
> production, or we don't go live.'"
