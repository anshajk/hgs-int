# 4 · Optional Stretch: Sandbox AWS Stack Deployment

> **Learners — Read First:** You do **NOT** need to run this script for Day 7, Day 9, or any milestone! Learning-agency AWS sandboxes are provided primarily for **AWS Bedrock model inference** from your laptop (**[Page 2](02-Local-Agent-Demos-1-and-2)** & **[Page 5](05-MCP-Demo-and-Chatbot)** against `http://localhost:3100`). Many agency sandboxes restrict `CloudFront` or `IAM` via SCPs. Only try this optional stretch if your sandbox permits EC2, CloudFront, ECR, and AgentCore.

*(Deploying into your own personal AWS account instead? Follow **[3 · Full AWS Stack (Own Account)](03-Full-AWS-Deployment)**.)*

**Prerequisites:** Docker Desktop or OrbStack (running), AWS CLI v2, Python 3.11+, `uv`.

---

## Step 1 — Load Sandbox Credentials & Set `LEARNER_ID`

Place your sandbox keys in `codebase/aws.env` (gitignored; auto-loaded by the script) or export them in your shell:

```bash
cp codebase/aws.env.example codebase/aws.env
# Fill in AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY (plus AWS_SESSION_TOKEN if given)
```

Set a short alphanumeric `LEARNER_ID` so your S3 bucket, ECR repo, Security Group, Secrets, and AgentCore Runtimes stay isolated:

```bash
export LEARNER_ID=alice    # use your first name / handle (defaults to 'sandbox')
export AWS_REGION=us-east-1
```

---

## Step 2 — Run Preflight ($0, ~10s)

Verifies your AWS identity, **automatically bootstraps the 3 workload IAM roles if missing** (when your sandbox allows `iam:CreateRole`), checks local Docker, and probes Bedrock (auto-switching to `us.amazon.nova-2-lite-v1:0` if Anthropic Marketplace isn't activated):

```bash
./codebase/deploy/ec2/learner_aws_stack.sh preflight
```

Expect: `Preflight PASSED — ready to run: ./codebase/deploy/ec2/learner_aws_stack.sh up`.

---

## Step 3 — Deploy & Verify (~10 minutes)

```bash
# 1. Provision Meridian (EC2 + CloudFront HTTPS) + Secrets + both AgentCore Runtimes
./codebase/deploy/ec2/learner_aws_stack.sh up

# 2. Smoke-test HTTPS + FastMCP + Triage Agent (writes a live ticket on dispute 29)
./codebase/deploy/ec2/learner_aws_stack.sh verify
```

**See it live:** Open the printed **`Ops Console (HTTPS)`** URL (`https://*.cloudfront.net`) → sign in as **`jason.soto@meridianbank.com`** → open **`/disputes/29`** → check **Linked tickets**.

---

## Step 4 — Tear Down Always (~4–8 minutes)

EC2 bills ~`$0.017/hr` while running. Remove all resources created under your `LEARNER_ID` when done:

```bash
./codebase/deploy/ec2/learner_aws_stack.sh down
```

---

## Instructor One-Time Sandbox Prep

Before class, the sandbox admin runs once to pre-create the 3 shared workload roles and attach the wide sandbox policy (`codebase/deploy/ec2/iam/learner-sandbox-policy.json`):

```bash
AWS_PROFILE=instructor-admin AWS_REGION=us-east-1 LEARNER_IAM_USER=learner-user \
  ./codebase/deploy/ec2/aws_stack.sh bootstrap-iam
```
