# Day 7 — Building & Deploying Production Agents

Today moves a Regulation E payment-dispute agent from **primitives on your laptop** to a **guarded, deployed cloud service** writing tickets into **Meridian Bank**.

## Progression at a Glance

| Stage | Meridian App + DB | Agent Compute | Model Provider | Cost |
|---|---|---|---|---|
| **A · Offline Mock (`--mock`)** | Bundled JSON fixture | Laptop | Deterministic mock | **$0** (no keys, no network) |
| **B · Local Hybrid** | Laptop (`localhost:3100` + Docker Postgres) | Laptop (`.venv` Python) | **AWS Bedrock** | Pennies per run |
| **C · Full AWS Stack** | **CloudFront HTTPS + EC2 `t4g.small`** | **Bedrock AgentCore Runtime** | **AWS Bedrock** | ~$0.017/hr until torn down |

## Follow in Order

1. **[1 · Local Meridian Setup](01-Local-Meridian-Setup)** — Boot Postgres, load the deterministic seed, mint scoped API keys, and start the Ops Console on `:3100`.
2. **[2 · Local Demos 1 & 2](02-Local-Agent-Demos-1-and-2)** — Run **Demo 1** (Agent · Tool · Handoff · Streaming) and **Demo 2** (`Triage → Evidence → Policy` + Guardrails + Ticket Write-Back), first with `--mock` and then live against AWS Bedrock.
3. **[3 · Deploy Everything on AWS](03-Full-AWS-Deployment)** — Stand up Meridian + the Triage Agent + FastMCP on your own AWS account (includes one-time IAM bootstrap).
4. **[4 · Learner Sandbox AWS Deploy](04-Learner-Sandbox-AWS-Deploy)** — Zero-IAM-admin deployment for instructor-provisioned sandbox accounts (`LEARNER_ID` isolated).
5. **[5 · Governed MCP Server, Copilot Host & Gradio Chatbot](05-MCP-Demo-and-Chatbot)** — Run the FastMCP server offline (`$0`), test safe-to-retry writes, connect **VS Code GitHub Copilot** via `.mcp.json`, and launch the **Gradio + OpenAI Agents SDK** web UI.

## Architecture Diagrams (Excalidraw)

Open any of these in VS Code (Excalidraw extension) or drag onto [excalidraw.com](https://excalidraw.com):

- **Demo 1 Primitives & Handoff:** `codebase/labs/build/demo/demo1-primitives-agents-and-handoffs.excalidraw`
- **Local vs. Full AWS Environments:** `codebase/labs/build/demo/local-vs-aws-execution-environments.excalidraw`
- **Full AWS Stack Topology:** `codebase/deploy/ec2/aws-meridian-agentcore-architecture.excalidraw`
- **MCP Architecture, Request Flow & 7 Live Tools:** `codebase/labs/integrate/fastmcp_intro/mcp-architecture-and-request-flow.excalidraw`
