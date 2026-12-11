# 5 · Governed MCP Server, Copilot Host & Gradio Chatbot

Run **one FastMCP server** (`codebase/labs/integrate/fastmcp_intro/server.py`) across four rungs — from a `$0` offline RBAC proof up to **VS Code GitHub Copilot** and a **Gradio + OpenAI Agents SDK** web chatbot.

---

## Step 0 — Install the MCP Lab Environment (Run Once)

Choose **either `uv` or `pip`** from the repository root:

**Option A — `uv`:**

```bash
cd codebase/labs/integrate/fastmcp_intro
uv sync
```

**Option B — `pip` + `venv`** *(skip if you already created the root `.venv` in [Page 2](02-Local-Agent-Demos-1-and-2))*:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install "fastmcp==4.2.6" "httpx>=0.28,<1" "tenacity>=9,<10" "boto3>=1.43,<2" "pytest>=8,<10"
```

---

## Rung 1 — `$0` Offline Two-Analyst RBAC Proof (Zero Keys)

No database, no AWS account, and no API keys required:

```bash
cd codebase/labs/integrate/fastmcp_intro

# With uv:
uv run --offline python demo.py

# Or with pip (root .venv active):
python demo.py
```

| Check | Analyst A (`type_a`) | Analyst B (`type_b`) | Why It Matters |
|---|---|---|---|
| `lookup_dispute("4417")` (Type A) | **ALLOWED** | **DENIED** (`Access denied`) | RBAC lives in code, not prompts |
| `lookup_dispute("9999")` (missing) | **DENIED** (`Access denied`) | **DENIED** (`Access denied`) | Anti-enumeration (403 == 404) |
| `search_policy("credit")` | **ALLOWED** | **ALLOWED** | Shared read, still audited |

Expected final line: `PASS: scope, safe denials, and shared policy.`

---

## Rung 2 — Safe-to-Retry Writes + Tenacity Backoff (`localhost:3100`)

Ensure **[1 · Local Meridian Setup](01-Local-Meridian-Setup)** is running (`http://localhost:3100`) and `MERIDIAN_KEY_A` / `MERIDIAN_KEY_B` are in `codebase/.env`:

```bash
cd codebase
set -a && source .env && set +a
make mcp-live

# Or run directly inside codebase/labs/integrate/fastmcp_intro:
uv run --offline python demo.py --write-demo --dispute 29   # uv
../../../../.venv/bin/python demo.py --write-demo --dispute 29  # pip (.venv)
```

Injects two deliberate faults around `create_ticket` on Dispute `29`:
1. **Attempt 1:** Simulated `503` before POST → waits `0.25s`.
2. **Attempt 2:** Real POST creates the ticket, then simulated timeout drops the response → waits `0.50s`.
3. **Attempt 3 + Replay:** Resends the same `Idempotency-Key` → recovers the original ticket (`replayed: true`, zero duplicates).

---

## Rung 3 — Live in VS Code GitHub Copilot (`.mcp.json`, All 7 Tools)

Workspace-root `.mcp.json` pre-configures **`meridianAnalystA`** (`--analyst a --live`) and **`meridianAnalystB`** (`--analyst b --live`) for VS Code's Copilot harness and Copilot CLI (auto-reading keys from gitignored `codebase/.env`).

1. Run **Chat: Open Customizations** (`⇧⌘P`) → **MCP Servers** → enable **`meridianAnalystA`** *(disable `meridianAnalystB` to test Type-A isolation)*.
2. Open a **New Chat** in **Copilot** mode and try:
   - *"List the top 5 Reg-E breached disputes in my queue."* → `list_disputes`
   - *"Investigate dispute 29 end to end: dispute details, evidence, Customer 360, recent account transactions, and matching Reg E policy."* → `lookup_dispute` + `get_dispute_evidence` + `get_customer_360` + `list_transactions` + `search_policy`
   - *"Look up dispute 1."* → `Access denied` (Type B is outside Analyst A's scope)
   - *"Create an investigation ticket on dispute 29 with idempotency key `copilot-29-v1`."* → `create_ticket`

### Seeded IDs Cheat Sheet (`localhost:3100`)

| Role / Scope | `dispute_id` | `account_id` (`list_transactions`) | `customer_id` (`get_customer_360`) | Customer |
|---|---|---|---|---|
| **Analyst A (`type_a`)** | **`29`** | **`7419`** *(10 txns)* | **`1986`** | Karen Peterson |
| **Analyst A (`type_a`)** | **`7`** | **`4037`** *(11 txns)* | **`4582`** | Sara Perez |
| **Analyst B (`type_b`)** | **`1`** | **`6582`** *(11 txns)* | **`4556`** | Kenneth Woods |

---

## Rung 4 — Conversational Gradio Web UI (OpenAI Agents SDK + `MCPServerStdio`)

Drive the **exact same `server.py`** from your own Python agent host (`chat_ui.py`) with collapsible tool-call cards and a live **Analyst A / Analyst B** RBAC toggle.

Install `gradio` (and `openai-agents[litellm]` if not already installed) into the root `.venv`:

```bash
# With pip:
source .venv/bin/activate
pip install "openai-agents[litellm]" gradio

# Or with uv:
uv pip install --python .venv/bin/python "openai-agents[litellm]" gradio
```

### Option A — `$0` Offline Mock Mode (No AWS or API Keys)

```bash
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py --mock
```

### Option B — Live Mode (AWS Bedrock + `localhost:3100` + Arize Phoenix)

```bash
aws sso login --profile "$AWS_PROFILE"
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py
```

Open **http://127.0.0.1:7860**:
- Click an example card as **Analyst A** to run a full multi-tool investigation on Dispute `29`.
- Flip **Active Analyst Identity** to **Analyst B** and ask for Dispute `29` → denied at the MCP boundary (with separate per-analyst conversation memory).
