# Hardened AWS-Only Stack: Meridian (EC2 + CloudFront HTTPS) + AgentCore Runtimes

Self-contained AWS deployment that keeps **Meridian Ops Console + Postgres**, the **Triage Agent**, and the **FastMCP server** inside any AWS account under a non-root IAM/SSO profile.

## Step 0 — One-time IAM Bootstrap (Required once per AWS account)

Because `aws_stack.sh up` runs as a least-privilege deployer without `iam:CreateRole`, an account administrator runs `bootstrap-iam` **once** to create the three workload roles (`MeridianConsoleEC2Role`, `MeridianTriageRuntimeRole`, `MeridianMcpRuntimeRole` from [`iam/`](./iam/)) and attach the scoped deployer policy:

```bash
export AWS_REGION=us-east-1

# Option A: IAM Identity Center (SSO) — creates workload roles + provisions inline policy to your Permission Set
AWS_PROFILE=your-admin-profile SSO_PERMISSION_SET_NAME=MeridianDeveloper \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam

# Option B: Existing IAM Role — creates workload roles + attaches inline deployer policy
AWS_PROFILE=your-admin-profile DEPLOYER_IAM_ROLE=YourDeployerRoleName \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam
```

*(If neither `SSO_PERMISSION_SET_NAME` nor `DEPLOYER_IAM_ROLE` is set, `bootstrap-iam` still creates the three workload roles and writes the rendered account-specific policy to `codebase/deploy/ec2/iam/deployer.local.json` so an admin can attach it manually.)*

### Bedrock Model Note on New AWS Accounts
By default, `meridian_triage_demo` calls `us.anthropic.claude-haiku-4-5-20251001-v1:0` (which requires submitting the one-time Anthropic use-case form + a valid AWS Marketplace payment method). To run without Anthropic Marketplace onboarding, pass a first-party Amazon model:

```bash
MODEL_ID=us.amazon.nova-2-lite-v1:0 ./codebase/deploy/ec2/aws_stack.sh up
```

### Custom VPC Override (Accounts Without a Default VPC)
If your AWS account removed its Default VPC, pass an internet-routable VPC + public subnet:

```bash
MERIDIAN_VPC_ID=vpc-... MERIDIAN_SUBNET_ID=subnet-... ./codebase/deploy/ec2/aws_stack.sh up
```

## What `aws_stack.sh up` provisions

1. **Private S3 staging bucket** (`meridian-triage-code-<account>-us-east-1`) — uploads a clean codebase archive (excluding `.env*`, `.envrc`, keys, `node_modules`, `.venv`) and the ARM64 Triage Agent `CodeZip`.
2. **Hardened `t4g.small` EC2 instance** (Amazon Linux 2023 ARM64, IMDSv2 required, encrypted 20 GiB `gp3`):
   - **Zero SSH keys / port `22`** — shell access uses AWS Systems Manager (`aws ssm start-session`).
   - **CloudFront-only ingress** — Security Group `meridian-console-cf-sg` allows TCP `:3100` **only** from AWS's managed CloudFront origin-facing prefix list (`com.amazonaws.global.cloudfront.origin-facing`), and local `nginx` enforces a secret `X-Origin-Verify` header before proxying to Next.js on `127.0.0.1:3101`.
   - **Postgres 16 + deterministic demo seed** — runs on `127.0.0.1:5432` via Docker Compose v2.
3. **CloudFront HTTPS distribution** (`https://*.cloudfront.net`) — uses `CachingDisabled` + `AllViewer` so both `Authorization: Bearer mrdn_...` API requests and Next.js `/login` Server Actions + `Secure` session cookies work without a custom domain.
4. **AWS Secrets Manager secrets** (`meridian/aws-stack/api-key-a` and `api-key-b`) — stores the freshly minted `type_a` and `type_b` Meridian keys; no plaintext keys are passed in AgentCore environment variables.
5. **Two Amazon Bedrock AgentCore Runtimes**:
   - **`meridian_triage_demo`** (`CodeZip`, `PYTHON_3_12`, [app.py](../../labs/build/demo/deploy/agentcore/app.py)) — reads live disputes/evidence/policies over HTTPS, calls Claude Haiku 4.5 on Bedrock, enforces the citation tripwire, and writes a ticket back into Meridian.
   - **`meridian_mcp`** (ARM64 ECR container, `MCP` protocol, [runtime_server.py](../../labs/integrate/fastmcp_intro/runtime_server.py)) — exposes `lookup_dispute`, `search_policy`, and write-enabled `create_ticket` with Tenacity retries against the same HTTPS Meridian instance.

## Commands

From the repository root:

```bash
export AWS_PROFILE=meridian-dev
export AWS_REGION=us-east-1

# Deploy or update everything
./codebase/deploy/ec2/aws_stack.sh up

# Inspect live URLs and ARNs
./codebase/deploy/ec2/aws_stack.sh status

# Run live HTTPS + MCP + Triage Agent smoke checks (creates a ticket on dispute 29)
./codebase/deploy/ec2/aws_stack.sh verify

# Tear down every resource when done (~$0.017/hr while EC2 is running)
./codebase/deploy/ec2/aws_stack.sh down
```

## Optional: fetch a key locally or open an SSM shell

```bash
# Retrieve the live type_a key into your current shell (never commit it)
export MERIDIAN_API_KEY="$(aws secretsmanager get-secret-value \
  --profile meridian-dev --region us-east-1 \
  --secret-id meridian/aws-stack/api-key-a \
  --query SecretString --output text)"

# Interactive shell on the EC2 box without SSH keys
aws ssm start-session --profile meridian-dev --region us-east-1 \
  --target "$(jq -r .instance_id codebase/deploy/ec2/.aws_stack_state.json)"
```
