# Meridian FDE — Production Agents & Enterprise Integration

Move a Regulation E payment-dispute agent from **primitives on your laptop** (Day 7) to a **deployed AWS cloud service** and **MCP enterprise integrations** (Day 9).

## Progression at a Glance

| Stage | Meridian App + DB | Agent Compute | Model Provider | Cost |
|---|---|---|---|---|
| **A · Offline Mock (`--mock`)** | Bundled JSON fixture | Laptop | Deterministic mock | **$0** (no keys, no network) |
| **B · Local Hybrid** | Laptop (`localhost:3100` + Docker Postgres) | Laptop (`.venv` Python) | **AWS Bedrock** | Pennies per run |
| **C · Full AWS Stack** | **CloudFront HTTPS + EC2 `t4g.small`** | **Bedrock AgentCore Runtime** | **AWS Bedrock** | ~$0.017/hr until torn down |

## Core Learner Path (Required for Class & Milestones)

> **Learners:** You only need **local Meridian (`localhost:3100`) + AWS Bedrock model access** from your laptop. You do **not** need to deploy EC2, CloudFront, or AgentCore Runtimes in your learning-agency sandbox.

### Day 7 — Building Production Agents
1. **[1 · Local Meridian Setup](01-Local-Meridian-Setup)** — Boot Postgres, load the deterministic seed, mint API keys, and start the Ops Console on `:3100`.
2. **[2 · Local Demos 1 & 2](02-Local-Agent-Demos-1-and-2)** — Run **Demo 1** (Agent · Tool · Handoff · Streaming) and **Demo 2** (`Triage → Evidence → Policy` + Guardrails + Ticket Write-Back), first with `--mock` (`$0`) and then live against AWS Bedrock.

### Day 9 — Enterprise Integration (MCP)
3. **[5 · MCP Server, VS Code Copilot & Gradio Chatbot](05-MCP-Demo-and-Chatbot)** — Build one FastMCP server over Meridian `/api/v1`, verify resilient writes (`Idempotency-Key` + Tenacity backoff), and connect it to **VS Code GitHub Copilot** (`.mcp.json`) and a **Gradio + OpenAI Agents SDK** web chatbot.

---

## Optional / Instructor Cloud Reference *(Not Required for Learners)*

Use these only if you are the instructor staging the live cloud demo or doing an optional self-hosted cloud stretch:

- **[3 · Full AWS Stack (Own AWS Account)](03-Full-AWS-Deployment)** — Host Meridian (`EC2 + CloudFront HTTPS`) + Triage Agent + FastMCP on your own AWS account.
- **[4 · Sandbox AWS Stack (Optional Stretch)](04-Learner-Sandbox-AWS-Deploy)** — Self-bootstrapping cloud stack for sandbox accounts that permit EC2, CloudFront, ECR, and AgentCore.

## Architecture Diagrams (Excalidraw)

Open any of these in VS Code (Excalidraw extension) or drag onto [excalidraw.com](https://excalidraw.com):

- **Day 7 · Demo 1 Primitives & Handoff:** `codebase/labs/build/demo/demo1-primitives-agents-and-handoffs.excalidraw`
- **Day 7 · Local vs. Full AWS Environments:** `codebase/labs/build/demo/local-vs-aws-execution-environments.excalidraw`
- **Day 7 · Full AWS Stack Topology:** `codebase/deploy/ec2/aws-meridian-agentcore-architecture.excalidraw`
- **Day 9 · MCP Architecture, Request Flow & 7 Live Tools:** `codebase/labs/integrate/fastmcp_intro/mcp-architecture-and-request-flow.excalidraw`
