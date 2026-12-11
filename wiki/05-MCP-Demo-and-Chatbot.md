# Day 9 · Enterprise Integration with MCP

Build **one FastMCP server** (`codebase/labs/integrate/fastmcp_intro/server.py`) over Meridian's backend APIs and plug **any MCP host** into it — a local CLI client, **VS Code GitHub Copilot**, or your own **OpenAI Agents SDK + Gradio** web app.

---

## Step 0 — Install the MCP Lab Environment (Run Once)

Choose **either `uv` or `pip`** from the repository root:

**Option A — `uv`:**

```bash
cd codebase/labs/integrate/fastmcp_intro
uv sync
```

**Option B — `pip` + `venv`** *(skip if you already created the root `.venv` on Day 7)*:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install "fastmcp==4.2.6" "httpx>=0.28,<1" "tenacity>=9,<10" "boto3>=1.43,<2" "pytest>=8,<10"
```

---

## Rung 1 — `$0` Offline MCP Walkthrough (Zero Keys, Zero Network)

Verify the MCP protocol (`initialize` → `tools/list` → `tools/call`) and `stderr` audit logging with zero setup:

```bash
cd codebase/labs/integrate/fastmcp_intro

# With uv:
uv run --offline python demo.py

# Or with pip (root .venv active):
python demo.py
```

---

## Rung 2 — Resilient Enterprise Writes: Retries + Idempotency (`localhost:3100`)

Ensure **[1 · Local Meridian Setup](01-Local-Meridian-Setup)** is running (`http://localhost:3100`) and your API key is saved in `codebase/.env`:

```bash
cd codebase
set -a && source .env && set +a
make mcp-live

# Or run directly inside codebase/labs/integrate/fastmcp_intro:
uv run --offline python demo.py --write-demo --dispute 29        # uv
../../../../.venv/bin/python demo.py --write-demo --dispute 29   # pip (.venv)
```

Injects two real-world network faults around `create_ticket` on Dispute `29`:
1. **Attempt 1:** Simulated `503` before POST → Tenacity backs off `0.25s`.
2. **Attempt 2:** Real POST creates the ticket, then a simulated timeout drops the response → backs off `0.50s`.
3. **Attempt 3 + Replay:** Resends the same `Idempotency-Key` → recovers the original ticket (`replayed: true`, zero duplicates).

---

## Rung 3 — Connect VS Code GitHub Copilot (`.mcp.json`, All 7 Live Tools)

Workspace-root `.mcp.json` registers the **`meridian`** MCP server (`server.py --live`) for VS Code's Copilot harness and Copilot CLI (auto-reading `MERIDIAN_API_KEY` from gitignored `codebase/.env` so zero secrets are stored in git).

1. Run **Chat: Open Customizations** (`⇧⌘P`) → **MCP Servers** → confirm **`meridian`** is enabled.
2. Open a **New Chat** in **Copilot** mode and try:
   - *"List the top 5 Reg-E breached disputes in the queue."* → `list_disputes`
   - *"Investigate dispute 29 end to end: dispute details, evidence, Customer 360, recent account transactions, and matching Reg E policy."* → `lookup_dispute` + `get_dispute_evidence` + `get_customer_360` + `list_transactions` + `search_policy`
   - *"Create an investigation ticket on dispute 29 with idempotency key `copilot-29-v1`."* → `create_ticket` *(run twice with the same key to see `replayed: true`)*

### Seeded Test IDs (`localhost:3100`)

| `dispute_id` | `account_id` (`list_transactions`) | `customer_id` (`get_customer_360`) | Customer | Reason |
|---|---|---|---|---|
| **`29`** *(marquee)* | **`7419`** *(10 txns)* | **`1986`** | Karen Peterson | `11.2` |
| **`7`** | **`4037`** *(11 txns)* | **`4582`** | Sara Perez | `11.3` |

---

## Rung 4 — Connect Your Own Agent App: Gradio + OpenAI Agents SDK (`chat_ui.py`)

Plug the **exact same unmodified `server.py`** into a custom Python web chatbot using OpenAI Agents SDK (`MCPServerStdio` + `SQLiteSession`) and Gradio.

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

Open **http://127.0.0.1:7860** — click any example prompt and expand the `🔧 MCP · <tool>` cards to inspect live tool arguments and JSON responses.
