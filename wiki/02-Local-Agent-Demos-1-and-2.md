# 2 · Local Agent Demos 1 & 2

Run the OpenAI Agents SDK workflows locally — first offline (`$0`), then live against **AWS Bedrock** and your local **Meridian API (`localhost:3100`)**.

---

## Step 0 — Create the Root Virtual Environment (Run Once)

From the repository root:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip certifi
export SSL_CERT_FILE="$(python -m certifi)"
pip install "openai-agents[litellm]" strands-agents bedrock-agentcore boto3 requests \
  "httpx>=0.28,<1" "tenacity>=9,<10" "fastmcp==4.2.6" slack_sdk "psycopg[binary]>=3.1" pytest
```

---

## Part A — Offline `--mock` Rehearsal ($0, Zero Keys)

Every demo works without AWS or a running server so you can verify the control flow first:

```bash
cd codebase/labs/build/demo

# Demo 1: Agent + Tool + Handoff + Streaming
python demo1_primitives.py --mock

# Demo 2: Triage -> Evidence -> Policy + Guardrails + Ticket Write-Back
python demo2_pipeline.py --dispute 29 --mock

# Demo 2 Tripwire: Force an uncited money claim and watch @output_guardrail block it
python demo2_pipeline.py --dispute 29 --mock --tripwire
```

| Run | What to Watch |
|---|---|
| `demo1_primitives.py` | `Triage` calls `load_dispute(29)` → hands off `Triage ➜ Evidence` → ends `✓ final agent: Evidence` |
| `demo2_pipeline.py` | Quarantines poisoned `chunk ['121']`, verifies `[chunk 1]` citation (`PASS`), writes ticket |
| `demo2_pipeline.py --tripwire` | `⛔ BLOCKED: uncited provisional-credit/refund claim` → routes to a `HUMAN REVIEW NEEDED` ticket |

---

## Part B — Live on AWS Bedrock + Local Meridian (`:3100`)

Ensure **[1 · Local Meridian Setup](01-Local-Meridian-Setup)** is running on `http://localhost:3100` and `codebase/labs/build/demo/.env` has your `MERIDIAN_API_KEY`.

### 1. Authenticate to AWS (`us-east-1`)

**Option A — Learning-Agency Sandbox Access Keys (`aws.env`):**

```bash
cp codebase/aws.env.example codebase/aws.env
# Paste AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY into codebase/aws.env, then export:
set -a && source codebase/aws.env && set +a
export AWS_DEFAULT_REGION=us-east-1
export SSL_CERT_FILE="$(python -m certifi)"   # avoids macOS Python CA errors
```

**Option B — Personal AWS Account with IAM Identity Center (SSO):**

```bash
export AWS_PROFILE=your-sso-profile
export AWS_DEFAULT_REGION=us-east-1
aws sso login --profile "$AWS_PROFILE"
export SSL_CERT_FILE="$(python -m certifi)"
```

> **Model tip:** Repo defaults use `us.anthropic.claude-haiku-4-5-20251001-v1:0` (`MODEL_FAST`) and `us.anthropic.claude-sonnet-4-6` (`MODEL_SMART`). If your AWS account hasn't completed Anthropic Marketplace onboarding yet, add `MODEL_FAST=bedrock/converse/us.amazon.nova-2-lite-v1:0` and `MODEL_SMART=bedrock/converse/us.amazon.nova-pro-v1:0` to `codebase/labs/build/demo/.env`.

### 2. Run Demo 1 & Demo 2 Live

```bash
source .venv/bin/activate
cd codebase/labs/build/demo

# 1. Live streaming primitives & handoff on Bedrock
python demo1_primitives.py

# 2. Full 3-agent pipeline -> writes a real cited recommendation ticket to localhost:3100
python demo2_pipeline.py --dispute 29

# 3. Trigger the live SDK @output_guardrail -> writes a HUMAN REVIEW ticket instead
python demo2_pipeline.py --dispute 29 --tripwire
```

**Verify in the product:** Refresh **http://localhost:3100/disputes/29** and check **Linked tickets** — both tickets are now recorded with audit rows.

### Optional (Instructor View) — Live Trace Waterfall UI

To inspect nested agent turns, tool JSON, and handoffs in a browser UI (`http://127.0.0.1:6006`):

```bash
pip install arize-phoenix openinference-instrumentation-openai-agents
PHOENIX_HOST=127.0.0.1 python -m phoenix.server.main serve
```

`demo1_primitives.py` and `demo2_pipeline.py` auto-detect `:6006` when running and skip it silently when absent.

Next (Day 9): **[5 · MCP Server, VS Code Copilot & Gradio Chatbot](05-MCP-Demo-and-Chatbot)** *(Cloud hosting on Pages [3](03-Full-AWS-Deployment) & [4](04-Learner-Sandbox-AWS-Deploy) is optional / instructor reference only.)*
