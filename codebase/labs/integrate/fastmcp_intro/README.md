# FastMCP: the small teaching version

Start with two tools, one scope check, and one audit function. This is a **real MCP server**:
FastMCP handles initialization, tool discovery, typed input schemas, tool calls,
and MCP tool errors. There is no LLM, cloud service, or paid key.

When launched with `--live` (or `--enable-writes`), this server upgrades
`lookup_dispute` and `search_policy` to live Meridian `/api/v1` endpoints and
exposes **all 7 Meridian tools** (`list_disputes`, `lookup_dispute`,
`get_dispute_evidence`, `get_customer_360`, `list_transactions`, `search_policy`,
and idempotent `create_ticket`) — ready to drive directly from **VS Code GitHub
Copilot** (the Copilot harness) and **Copilot CLI** via workspace-root
[`.mcp.json`](../../../../.mcp.json).

For AWS hosting, follow [Deploy the same server to AgentCore Runtime](agentcore/README.md).
It includes the container, IAM setup, deployment commands, and optional cloud writes.
The existing stdio demo below is unchanged.

## Reading order

Each file has one job:

| File | What to explain |
|---|---|
| [server.py](server.py) | MCP tool definitions, scope checks, and audit decisions |
| [meridian_api.py](meridian_api.py) | Local HTTP calls, identity checks, and the retry policy |
| [demo.py](demo.py) | The client walkthrough and readable output |
| [chat_ui.py](chat_ui.py) | Conversational Gradio web UI using OpenAI Agents SDK + `MCPServerStdio` |

For the write example, follow these calls:

```text
server.py: create_ticket            expose the MCP tool and audit its result
  -> MeridianAPI.create_ticket     validate input and open an HTTP session
    -> check_identity              verify the key supports safe writes
    -> post_ticket                 one HTTP attempt, decorated with @retry
```

`post_ticket` is a normal class method: there is no retry function nested inside
a tool. Two named flags simulate the unavailable backend and lost response,
instead of a numeric simulation stage and `nonlocal` state.

On the client side, `main` runs the two `analyst_demo` sessions and, optionally,
`write_demo`. Read those teaching steps first. `server_session` handles subprocess
setup, cleanup, and audit output so each step can focus on its MCP calls.

## Run it

Requires Python 3.11+ (with either **`uv`** or standard **`pip` + `venv`**).

**Option A — Using `uv` (from the repository root):**

```bash
cd codebase/labs/integrate/fastmcp_intro
uv sync
uv run --offline python demo.py
uv run --offline pytest -q
```

**Option B — Using `pip` + `venv` (from the repository root):**

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install "fastmcp==4.2.6" "httpx>=0.28,<1" "tenacity>=9,<10" "boto3>=1.43,<2" "pytest>=8,<10"

cd codebase/labs/integrate/fastmcp_intro
python demo.py
pytest -q
```

`uv sync` downloads dependencies once into this folder's own `.venv`; it does not
change the agent's dependencies. After setup, the demo and tests run offline:
zero keys, zero network calls, $0 for the default walkthrough. The optional
write walkthrough below connects to localhost and creates a real ticket.

The [client](demo.py) launches the [server](server.py) as a subprocess for each
analyst, communicating through stdio using FastMCP's MCP client, not direct Python
function calls.

Expected outcomes:

| Call | Analyst A | Analyst B |
|---|---|---|
| `lookup_dispute("4417")` (Type A) | Dispute returned | MCP tool error |
| `lookup_dispute("9999")` (missing) | MCP tool error | Same denial as 4417 |
| `search_policy("credit")` | Matching policy | Matching policy |

The final line is `PASS: scope, safe denials, and shared policy.` A failed check
exits nonzero.

The demo groups output by analyst, numbers each tool call, and displays results
as readable fields rather than raw Python dictionaries:

```text
Analyst A | scope: type_a
============================================================================
  Tools: lookup_dispute, search_policy

  1. lookup_dispute("4417") -- Type-A dispute
     ALLOWED
     dispute_id     4417
     dispute_type   A
     merchant       NORTHGATE DIGITAL

  2. lookup_dispute("9999") -- missing dispute
     DENIED
     Access denied

  ...

  Audit trail
  DECISION  IDENTITY    TOOL              RESOURCE
  ALLOW     analyst_a   lookup_dispute    dispute/4417
  DENY      analyst_a   lookup_dispute    dispute/9999
  ALLOW     analyst_a   search_policy     policy?q=credit
```

The server still writes JSON audit entries to **stderr**, keeping its stdout
reserved for MCP protocol messages. The demo captures that stderr and presents
the audit entries as a table after each analyst's session. It quiets FastMCP's
routine logging (including expected denial logs), while displaying tool errors
in the walkthrough and forwarding other captured diagnostics to stderr. Captured
logs are processed even if a session fails; temporary files are cleaned up
automatically. Running the server directly leaves its logging unchanged.

## Safe-to-retry writes + Tenacity backoff

The two concepts solve different problems:

- **Idempotency:** reusing the same key for the same logical write returns the
  original ticket instead of creating another.
- **Backoff:** Tenacity waits between attempts rather than hammering an
  unavailable service. Retrying alone does not prevent duplicate writes.

The flow remains MCP end to end:

```text
demo.py --write-demo
  -> MCP create_ticket(...)
    -> MeridianAPI.post_ticket: Tenacity wraps the HTTP POST
      -> local Meridian API: scope checks, database write, idempotency
```

### Run the optional write walkthrough

Start the local Meridian database and console first. Use a Type-A analyst key
from your local app; credentials are never MCP tool arguments.

If your keys are in your own trusted, shell-compatible
[`codebase/.env`](../../../.env), load it explicitly from `codebase/`:

```bash
set -a
source .env
set +a
export MERIDIAN_BASE_URL=http://localhost:3100/api/v1
cd labs/integrate/fastmcp_intro

# With uv:
uv sync
uv run --offline python demo.py --write-demo --dispute 29

# Or with pip (when your .venv is active):
python demo.py --write-demo --dispute 29
```

The client uses exported `MERIDIAN_KEY_A`, or `MERIDIAN_API_KEY` if the former
is absent. Merely having a `.env` file does not export its contents.
`--offline` here tells **uv** not to download packages; the optional walkthrough
still makes HTTP requests to your local app.

**This creates a real ticket.** It uses a fresh idempotency key for each complete
demo run, so running the command again creates another ticket. Within a run,
all HTTP retries and the repeated MCP call share one key and identical payload.
Choose an existing Type-A dispute if your seed does not use 29.

### What the class sees

The write walkthrough deliberately injects two labelled failures in the MCP
server's outbound request code. The app itself is not made flaky:

| Attempt | What happens | Result |
|---|---|---|
| 1 | SIMULATED backend unavailable, before sending the POST | Wait 0.25s |
| 2 | Real POST succeeds, then a SIMULATED timeout discards its response | Wait 0.50s |
| 3 | POST repeats with the same idempotency key | Original ticket returned, replay marked |
| Explicit second MCP call | Same key and payload again | Same ticket ID, replay marked |

This demonstrates the important ambiguity: **a timeout does not mean the write
failed**. The first successful HTTP request already created the ticket.

The output includes the recovered ticket ID, replay status, a collected retry
trace with failure reasons and wait durations, and an audit table:

```text
  Retry trace (collected from the server)
  Attempt 1 failed: SIMULATED: backend unavailable before the request
    Backoff 0.25s, then retry
  Attempt 2 failed: SIMULATED: response lost after Meridian accepted the ticket
    Backoff 0.50s, then retry
```

### Read the retry policy

In [meridian_api.py](meridian_api.py), `post_ticket` carries the retry policy:

```python
@retry(
    retry=retry_if_exception(retryable),
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=0.25, max=1),
    before_sleep=log_retry,
    reraise=True,
)
```

Only HTTP **502/503/504**, network errors, and timeouts are retried. There are at
most four POST attempts, with waits of **0.25s, 0.50s, and 1.00s**; each HTTP request
has a 10-second timeout. Authentication/authorization failures, validation
errors, and other HTTP statuses (including 429) fail immediately. A production
429 policy should respect `Retry-After`; production backoff should usually add
jitter. The deterministic waits here are easier to teach.

Before attempting the POST, the tool checks `/me`: its key must match the startup
analyst's scope and have a `learnerId`, because Meridian's replay protection only
applies to learner-scoped keys. The API remains authoritative for dispute access.
The two original lookup/policy tools still use their local sample data.

In the local stdio path, the tool is only registered with `--enable-writes`
and an exported `MERIDIAN_API_KEY`. `--simulate-failures` is separate and explicit;
normal write-enabled server use does not inject errors. This path allows only
localhost HTTP destinations; redirects are not followed, and environment HTTP
proxies are disabled. The default demo never forwards a key or enables writes.
The separate [Runtime adapter](runtime_server.py) explicitly opts into remote
HTTPS writes when configured with a Secrets Manager ARN; see the
[deployment guide](agentcore/README.md).

These are **sequential retry/replay demonstrations**, not an exactly-once
guarantee under arbitrary concurrent writes. There is no retry of the entire
MCP call: the bounded Tenacity policy wraps the outbound POST only. Keep the
same key when recovering an uncertain outcome; do not generate one per attempt.
Never reuse a key for a different operation.

## Teach it in this order

1. **Start with a normal function.** In [server.py](server.py), `lookup_dispute`
   accepts a dispute ID and returns a dictionary.
2. **Add `@mcp.tool`.** The function now has a discoverable MCP name, description,
   and input schema. No hand-written JSON-RPC dispatcher.
3. **Read the scope check.** Analyst A can read Type A; B can read Type B.
   The allow/deny decision is code, not an instruction in a prompt.
4. **Read `audit`.** Both successful and denied access emit an entry, including
   the acting identity and scope. Missing records get the same tool error as
   inaccessible records, without disclosing whether a record exists.
5. **Run [demo.py](demo.py).** The same tool call gives different answers under
   two startup identities. Both analysts can search the shared policy text;
   unmatched searches return an empty list.

To connect another stdio MCP client in offline fixture mode, configure it to launch:

```bash
uv run --offline --directory /absolute/path/to/fastmcp_intro python server.py --analyst a
```

Replace the directory with this folder's absolute path. Running the command alone
waits for MCP messages on stdin; it is not an interactive command-line chat.

## Live Demo in VS Code GitHub Copilot Host (All 7 Tools)

This repository includes workspace-root [`.mcp.json`](../../../../.mcp.json) in the
portable `mcpServers` format read natively by VS Code's Copilot harness and
GitHub Copilot CLI (avoiding deprecated `.vscode/mcp.json` migration warnings).
It defines **`meridianAnalystA`** (`--analyst a --live`) and
**`meridianAnalystB`** (`--analyst b --live`) with zero credentials in git: each
server reads `MERIDIAN_KEY_A` / `MERIDIAN_KEY_B` from the environment or your
gitignored `codebase/.env` / `codebase/.envrc`.

### 1. Live tools exposed with `--live`

| Tool | Meridian Endpoint | Behavior & RBAC |
|---|---|---|
| `list_disputes(status, breached_only, limit)` | `GET /api/v1/disputes` | Lists disputes visible to the analyst's scope (`type_a` or `type_b`) |
| `lookup_dispute(dispute_id)` | `GET /api/v1/disputes/{id}` | Full dispute record; uniform `Access denied` on out-of-scope or missing IDs |
| `get_dispute_evidence(dispute_id)` | `GET /api/v1/disputes/{id}/evidence` | Card network, core banking, and CRM artifacts; uniform `Access denied` on 403/404 |
| `get_customer_360(customer_id)` | `GET /api/v1/customers/{id}` | Customer profile, accounts, recent transactions, and scope-filtered disputes |
| `list_transactions(account_id, limit)` | `GET /api/v1/transactions` | Recent ledger entries for an account |
| `search_policy(query)` | `GET /api/v1/policies?q=…` | Live Reg E policy chunks with multi-word keyword fallback |
| `create_ticket(dispute_id, subject, body, idem_key)` | `POST /api/v1/disputes/{id}/tickets` | Verifies `/me` (`learnerId` + scope), retries transient 5xx/timeouts with Tenacity + `Idempotency-Key` |

### 2. Start & invoke from VS Code Copilot Chat

1. Ensure local Meridian is up (`cd codebase && make up && make web`), keys are
   saved in `codebase/.env` (or `codebase/.envrc` — task `01 - Save Analyst Keys To Env`
   mints them automatically), and this lab's virtualenv exists
   (`cd codebase/labs/integrate/fastmcp_intro && uv sync`).
2. In VS Code Chat (**Copilot** harness), run **Chat: Open Customizations** ->
   **MCP Servers** (or **MCP: List Servers**) to confirm **`meridianAnalystA`**
   and **`meridianAnalystB`** from [`.mcp.json`](../../../../.mcp.json) are enabled.
3. Ask Copilot in Chat (enable **`meridianAnalystA`**, disable `meridianAnalystB`
   or specify `meridianAnalystA` in your prompt):
   - *"List the top 5 Reg-E breached disputes in my queue."*
   - *"Investigate dispute 29 end to end: pull the dispute, its evidence, the customer 360 profile, recent account transactions, and the matching Regulation E provisional credit policy."*
   - *"Now try looking up dispute 1."* -> Copilot receives `Access denied` (Type B is outside Analyst A's scope, indistinguishable from a missing ID).
   - *"Create an investigation ticket on dispute 29 summarizing the provisional credit deadline with idempotency key `vscode-demo-29-v1`."* (Run it a second time with the same key to show `replayed: true`!)

### 3. Conversational Gradio Web UI (OpenAI Agents SDK + FastMCP)

To show the **exact same `server.py`** plugged into your own custom agent host
instead of VS Code, launch [chat_ui.py](chat_ui.py) from the repository root:

```bash
# Live mode: Bedrock LLM + all 7 live Meridian /api/v1 tools + Arize Phoenix traces
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py

# $0 offline floor: real MCP stdio against server.py fixtures, zero AWS or API keys
.venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py --mock
```

Open **`http://127.0.0.1:7860`**. Use the **Active Analyst Identity** radio toggle
(`Analyst A` vs `Analyst B`) to switch RBAC scopes live on screen, expand any
`🔧 MCP · <tool_name>` accordion to inspect raw tool arguments/results, and watch
full OpenTelemetry traces in Arize Phoenix (`http://127.0.0.1:6006`).

## What heavy lifting does `@mcp.tool` do?

In [server.py](server.py), the decorator turns an ordinary Python function into
a **discoverable, callable MCP tool**:

```python
@mcp.tool
def lookup_dispute(dispute_id: str) -> dict[str, str]:
    """Look up a dispute if the startup analyst's scope permits it."""
    # Scope check, audit, and data lookup live in the function body.
```

By registering this function, you let FastMCP handle the protocol plumbing:

| Heavy lifting | How it works |
|---|---|
| Tool registration | Uses the function name, `lookup_dispute`, as the tool name |
| Tool description | Uses the docstring to explain the tool to clients and models |
| Input schema generation | Uses parameter names and type hints to describe accepted arguments |
| Argument validation | Checks incoming arguments against the declared input types |
| Call routing | Dispatches an MCP tool call to the registered Python function |
| Result serialization | Converts the returned dictionary into an MCP tool result |
| Tool error reporting | Converts failures such as `ToolError` into MCP error results |

**Registration is not execution.** The decorator registers the function when
`create_server` runs; the function body executes only when a client calls the tool.

The responsibilities are separate:

```text
@mcp.tool  -> expose the function as an MCP tool
mcp.run()  -> serve the MCP connection
Your code  -> enforce scope, write audit entries, and perform business logic
```

The decorator does **not** automatically authenticate analysts, enforce our
dispute-specific access rules, or provide an LLM. Those remain separate concerns.

## What the badge means (and does not mean)

`--analyst a` / `--analyst b` is a **local identity simulation**, selected by whoever
launches the process. It is not authentication: anyone controlling that command
can choose either badge. Each process has one fixed badge; the model cannot
choose an identity or scope through tool arguments.

An HTTP deployment would instead need verified authentication and per-request
identity. Do not expose this startup-badge example as a multi-user service.
Likewise, stderr audit output is for teaching, not a durable, tamper-proof audit
store. It records valid calls entering these tools, not protocol/schema rejections
handled by FastMCP before tool execution.
