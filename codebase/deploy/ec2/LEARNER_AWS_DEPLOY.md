# Optional Stretch: Sandbox AWS Deployment (`learner_aws_stack.sh`)

> **Note for Learners:** Deploying the full cloud stack (`EC2 + CloudFront + AgentCore`) is an **optional stretch**, not required for Day 7, Day 9, or any milestone. Your sandbox AWS keys are primarily used for **Bedrock model calls from your laptop** while Meridian runs locally on `http://localhost:3100`.

Use [`learner_aws_stack.sh`](./learner_aws_stack.sh) when testing full cloud deployment inside a sandbox AWS account. If the 3 workload IAM roles (`MeridianConsoleEC2Role`, `MeridianTriageRuntimeRole`, `MeridianMcpRuntimeRole`) do not exist yet, `preflight` automatically attempts `./aws_stack.sh bootstrap-iam` when permitted by the sandbox.

---

## 1. Instructor One-Time Sandbox Prep (Done Before Class)

When setting up a cohort sandbox AWS account, the instructor runs **one command** as account admin to pre-create the 3 shared workload roles (`MeridianConsoleEC2Role`, `MeridianTriageRuntimeRole`, `MeridianMcpRuntimeRole`) and attach the wide sandbox policy ([`iam/learner-sandbox-policy.json`](./iam/learner-sandbox-policy.json)) to the learner IAM role/user:

```bash
export AWS_REGION=us-east-1

# Pre-create the 3 workload roles + attach wide sandbox permissions to a learner IAM user or role:
AWS_PROFILE=instructor-admin LEARNER_IAM_USER=example-user \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam
# (or pass LEARNER_IAM_ROLE=<role-name> / SSO_PERMISSION_SET_NAME=<permission-set>)
```

---

## 2. Learner Workflow (During Class)

### Step 1 — Load Your Provided Sandbox Credentials

Either put your sandbox keys into `codebase/aws.env` (`cp codebase/aws.env.example codebase/aws.env` — auto-loaded by the script) or export them in your terminal.

*(If multiple learners share the same AWS sandbox account, set a unique `LEARNER_ID` so your buckets, secrets, and runtimes never collide:)*

```bash
export LEARNER_ID=alice    # optional; defaults to 'sandbox' if you have your own account
```

### Step 2 — Run Preflight (10 seconds, $0)

Verifies your AWS login, confirms the instructor's 3 pre-provisioned roles exist, checks local Docker, and auto-detects an active Bedrock model (falling back cleanly to `us.amazon.nova-2-lite-v1:0` if Anthropic Marketplace isn't activated on the sandbox):

```bash
./codebase/deploy/ec2/learner_aws_stack.sh preflight
```

### Step 3 — Deploy, Verify & Tear Down

```bash
# 1. Deploy Meridian (EC2 + CloudFront HTTPS) + Triage Agent + FastMCP (~10 min)
./codebase/deploy/ec2/learner_aws_stack.sh up

# 2. Smoke-test HTTPS + FastMCP + Triage Agent (creates ticket on dispute 29)
./codebase/deploy/ec2/learner_aws_stack.sh verify

# 3. Tear down everything when finished (~4-8 min)
./codebase/deploy/ec2/learner_aws_stack.sh down
```
