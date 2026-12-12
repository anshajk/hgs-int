# 3 · Optional / Instructor Reference: Full AWS Stack (Own Account)

> **Learners — Read First:** Full cloud deployment (`EC2 + CloudFront + AgentCore`) is **NOT required** for Day 7, Day 9, or any course milestone. All learner labs run Meridian locally (`localhost:3100`) and call AWS Bedrock from your laptop (**[Page 2](02-Local-Agent-Demos-1-and-2)** & **[Page 5](05-MCP-Demo-and-Chatbot)**). Use this page only if you are the instructor or deploying into your own personal AWS account as an optional stretch.

Why only **Demo 2's** workflow is deployed:
- **Demo 1** is an incomplete teaching trace (stops before evidence retrieval, guardrails, or write-back). Keep it local.
- **Demo 2** is a complete unit of work (`Sense → Think → Guard → Act`). On AWS, `codebase/deploy/ec2/aws_stack.sh` hosts both **Meridian** and the **AgentCore Runtimes** inside your AWS account.

---

## What Gets Deployed (`us-east-1`)

- **Meridian App + Postgres (`t4g.small` EC2 + CloudFront HTTPS):**
  - Zero SSH keys / port `22` closed (managed via **AWS Systems Manager**).
  - Security Group locks `:3100` to CloudFront's managed prefix list + `nginx` enforces a secret `X-Origin-Verify` header.
  - **CloudFront** provides a trusted `https://*.cloudfront.net` URL out of the box (no custom domain required).
- **AWS Secrets Manager:** Stores freshly minted `type_a` and `type_b` Meridian keys (never passed as plaintext env vars).
- **Amazon Bedrock AgentCore Runtimes (`$0` idle compute):**
  1. `meridian_triage_demo` (`PYTHON_3_12` ARM64 `CodeZip` — `codebase/labs/build/demo/deploy/agentcore/app.py`)
  2. `meridian_mcp` (ARM64 ECR container — `codebase/labs/integrate/fastmcp_intro/runtime_server.py`)

---

## Step 1 — One-Time IAM Bootstrap (Admin, Once per Account)

Creates the 3 least-privilege workload roles (`codebase/deploy/ec2/iam/`) and attaches the scoped deployer policy to your non-root SSO Permission Set (or IAM role):

```bash
export AWS_REGION=us-east-1

# With IAM Identity Center (SSO):
AWS_PROFILE=your-admin-profile SSO_PERMISSION_SET_NAME=YourPermissionSet \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam

# Or with an existing IAM Role:
AWS_PROFILE=your-admin-profile DEPLOYER_IAM_ROLE=YourDeployerRoleName \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam
```

---

## Step 2 — Bring Up the Stack (~10 minutes)

Switch to your **non-root** deployer profile (Docker/OrbStack must be running locally to build the ARM64 MCP image):

```bash
export AWS_PROFILE=your-dev-profile
export AWS_REGION=us-east-1

# Default (Anthropic Claude Haiku 4.5):
./codebase/deploy/ec2/aws_stack.sh up

# Or with first-party Amazon Nova (no Marketplace onboarding required):
MODEL_ID=us.amazon.nova-2-lite-v1:0 ./codebase/deploy/ec2/aws_stack.sh up
```

---

## Step 3 — Verify End-to-End

```bash
./codebase/deploy/ec2/aws_stack.sh verify
./codebase/deploy/ec2/aws_stack.sh status
```

What `verify` proves:
1. CloudFront HTTPS `/api/v1/health` returns `200`, `/login` returns `200`, unauthenticated `/api/v1/disputes/29` returns `401`.
2. **FastMCP Runtime** answers SigV4-signed `tools/list` and `search_policy` over MCP `2026-07-28`.
3. **Triage Agent Runtime** reads dispute `29` over HTTPS, streams Bedrock, checks the citation guardrail, and writes a live ticket.
4. Open the printed **`Ops Console (HTTPS)`** URL → sign in as **`jason.soto@meridianbank.com`** → open **`/disputes/29`** to see the cloud-written ticket.

*(Optional: to run local `demo2_pipeline.py` against your AWS-hosted Meridian, export `MERIDIAN_BASE_URL="$(jq -r .api_base_url codebase/deploy/ec2/.aws_stack_state.json)"` and fetch `MERIDIAN_API_KEY` from Secrets Manager as shown in `codebase/deploy/ec2/AWS_STACK.md`.)*

---

## Step 4 — Tear Down Always (~4–8 minutes)

EC2 bills ~`$0.017/hr` while running. When finished, delete every resource (Runtimes, CloudFront, EC2, Security Group, Secrets, ECR, S3, and Logs):

```bash
./codebase/deploy/ec2/aws_stack.sh down
```
