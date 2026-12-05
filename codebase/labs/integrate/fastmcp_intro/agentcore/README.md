# Host the same FastMCP server on AgentCore Runtime

This packages our Python server, **not** a Gateway/OpenAPI replacement. No LLM,
Bedrock model access, Gateway, Memory resource, Kubernetes, or database is needed
for its two fixture-backed tools. AWS hosting itself is billable.

The local [stdio demo](../demo.py) is unchanged. The small
[Runtime adapter](../runtime_server.py) reuses [create_server](../server.py),
serving stateless Streamable HTTP at `0.0.0.0:8000/mcp` and health at `/ping`.
The container runs as a non-root user and installs dependencies from the lockfile.
The [build-context allowlist](../.dockerignore) excludes credentials and other files.

## What needs to be running?

| Mode | Dependencies |
|---|---|
| Local fixture demo | Python and installed project dependencies |
| Hosted fixture demo (default) | ECR image, AgentCore Runtime, IAM |
| Hosted `create_ticket` | Above, plus Secrets Manager and a reachable Meridian HTTPS API backed by its database |

AgentCore does **not** host Meridian or Postgres for you. The MCP server talks
only to the Meridian HTTP API, never directly to Postgres. Your Mac's `localhost`
is not reachable from an AWS runtime. Deploy Meridian separately or use an
existing authorized instance; keys minted by your local database will not
automatically work on another instance.

## Authentication: three different roles

| Identity | Job | Policy |
|---|---|---|
| Deployer: your AWS CLI login | Push image; create/update Runtime; pass its role | [deployer-policy.json](deployer-policy.json) |
| Execution role: assumed by AgentCore | Pull the image; write logs; optionally read one secret | [trust-policy.json](trust-policy.json), [execution-policy.json](execution-policy.json) |
| Caller: client AWS login | Invoke this Runtime | [invoker-policy.json](invoker-policy.json) |

An administrator does the one-time IAM bootstrap below. The deployer policy
deliberately cannot create IAM roles or grant itself additional permissions.
`iam:PassRole` is limited to this one execution role and the AgentCore service.
Runtime creation is region-scoped; manage/invoke permissions are restricted to
the teaching runtime name. After creation, you can narrow them to its exact ARN
and endpoint ARNs.

We use AgentCore's default **IAM/SigV4 inbound authentication**. Boto3 signs the
requests; an ordinary unsigned MCP URL client will not work. There is no public,
unauthenticated AWS endpoint and no Cognito setup in this path.
For Inspector/browser/third-party clients without SigV4 support, configure a JWT
authorizer instead, following the [AWS MCP guide](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp.html).
That is a different client/authentication setup.

**Important:** IAM identifies who may invoke the server. It does not map callers
to Meridian analysts. This teaching deployment has one startup analyst and, if
enabled, one shared backend key. All authorized callers use that seat.
Deploy a second runtime with a separate role/key for another seat; production
per-user identity/credential delegation is outside this example.
The lookup and policy tools still use fixtures even when ticket writes are enabled.

## 1. Prepare your Mac

Install AWS CLI v2 if missing (`brew install awscli`). Docker/OrbStack, `uv`, and
Python 3.11+ are also required. Use a current AWS CLI with
`bedrock-agentcore-control` support.

From the repository root:

```bash
cd codebase/labs/integrate/fastmcp_intro
uv sync --frozen
uv run --offline pytest -q

aws configure sso                       # once; choose your training account
export AWS_PROFILE=your-training-profile
aws sso login --profile "$AWS_PROFILE"
export AWS_PAGER=""
export AWS_REGION=us-east-1             # choose a region supporting AgentCore
export ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text)"
export EXECUTION_ROLE_ARN="arn:aws:iam::$ACCOUNT_ID:role/MeridianMcpRuntimeRole"
export REGISTRY="$ACCOUNT_ID.dkr.ecr.$AWS_REGION.amazonaws.com"
export IMAGE_URI="$REGISTRY/meridian-mcp:v1"
```

Replace the profile name. The names `meridian_mcp`, `meridian-mcp`, and
`MeridianMcpRuntimeRole` below match the shipped policies; if you rename them,
update the policies too. Use a dedicated training account and role.

Optionally prove the container locally first; **no AWS login is needed** for
these commands:

```bash
docker buildx build --platform linux/arm64 --provenance=false \
  --load -t meridian-mcp:local .
docker run --rm --name meridian-mcp-local \
  -p 127.0.0.1:8000:8000 meridian-mcp:local
# In a second terminal:
curl --fail http://127.0.0.1:8000/ping
# {"status":"Healthy"}
```

Stop with Ctrl-C in the first terminal. The local HTTP container has no inbound
authentication of its own: keep its published port on loopback. AWS supplies
IAM authentication in front of it. Do not copy your local environment into it.

## 2. Administrator: create the execution role and grant access

Render the four templates for your account and region:

```bash
for policy in trust execution deployer invoker; do
  sed -e "s/__ACCOUNT_ID__/$ACCOUNT_ID/g" \
      -e "s/__REGION__/$AWS_REGION/g" \
      "agentcore/$policy-policy.json" > "agentcore/$policy.local.json"
done
```

The generated account-specific files are gitignored. Review them before use.
An IAM administrator runs:

```bash
aws iam create-role \
  --role-name MeridianMcpRuntimeRole \
  --assume-role-policy-document file://agentcore/trust.local.json
aws iam put-role-policy \
  --role-name MeridianMcpRuntimeRole --policy-name MeridianMcpRuntime \
  --policy-document file://agentcore/execution.local.json
```

In IAM or IAM Identity Center, the administrator grants the deploying identity
the rendered deployer policy and the client identity the rendered invoker policy.
If you are both, your login needs both. Do **not** attach the deployer policy
to the runtime execution role.

For example, for an existing IAM **role** (not an SSO-managed role), an
administrator can attach an inline policy with:

```bash
aws iam put-role-policy --role-name YOUR_EXISTING_DEPLOYER_ROLE \
  --policy-name DeployMeridianMcp \
  --policy-document file://agentcore/deployer.local.json
aws iam put-role-policy --role-name YOUR_EXISTING_CALLER_ROLE \
  --policy-name InvokeMeridianMcp \
  --policy-document file://agentcore/invoker.local.json
```

For SSO-managed roles, edit the Identity Center permission set and reprovision
the account assignment instead. Organization SCPs and permission boundaries can
still deny these actions. Allow a short IAM propagation delay before deployment.
No `bedrock:InvokeModel` permission is needed by this MCP server.

## 3. Deployer: build and push the ARM64 image

These commands create billable AWS resources. They do not deploy Meridian.

```bash
aws ecr create-repository --repository-name meridian-mcp \
  --image-scanning-configuration scanOnPush=true
aws ecr get-login-password \
  | docker login --username AWS --password-stdin "$REGISTRY"
docker buildx build --platform linux/arm64 --provenance=false \
  --tag "$IMAGE_URI" --push .
```

If the repository already exists, skip its creation. Use a fresh version tag
for each release, rather than overwriting `v1` for an existing deployment.

## 4. Deployer: create the Runtime

```bash
aws bedrock-agentcore-control create-agent-runtime \
  --agent-runtime-name meridian_mcp \
  --agent-runtime-artifact "{\"containerConfiguration\":{\"containerUri\":\"$IMAGE_URI\"}}" \
  --role-arn "$EXECUTION_ROLE_ARN" \
  --network-configuration '{"networkMode":"PUBLIC"}' \
  --protocol-configuration '{"serverProtocol":"MCP"}' \
  --environment-variables '{"MERIDIAN_ANALYST":"a"}' \
  > agentcore/runtime.local.json

export AGENT_RUNTIME_ID="$(uv run --offline python -c \
  'import json; print(json.load(open("agentcore/runtime.local.json"))["agentRuntimeId"])')"
export AGENT_RUNTIME_ARN="$(uv run --offline python -c \
  'import json; print(json.load(open("agentcore/runtime.local.json"))["agentRuntimeArn"])')"

aws bedrock-agentcore-control get-agent-runtime \
  --agent-runtime-id "$AGENT_RUNTIME_ID" --query '{status:status,failure:failureReason}'
```

Repeat the last read-only command until status is `READY`. If it is
`CREATE_FAILED`, stop and investigate `failureReason`; do not recreate blindly.
No authorizer option is supplied: IAM/SigV4 is the default.
`PUBLIC` enables public-network backend access; it does not disable IAM.
ARM64 is the default Runtime architecture and matches our build.

## 5. Caller: invoke the hosted tools

```bash
uv run --offline python runtime_client.py
```

The [read-only smoke client](../runtime_client.py) uses the normal AWS credential
chain, invokes `tools/list`, then calls `search_policy("credit")`. It prints the
tool names and the policy result. It never creates a ticket.
The Boto3 request includes MCP 2026-07-28's per-request capability metadata and
method headers. One runtime session ID is reused for both requests.

Expected tools by default: `lookup_dispute`, `search_policy`. To see audit output:

```bash
aws logs tail "/aws/bedrock-agentcore/runtimes/$AGENT_RUNTIME_ID-DEFAULT" \
  --since 10m
```

401/403 means caller IAM/authentication; `iam:PassRole` errors mean deployer
permissions; image-pull errors usually mean ECR region, architecture, or execution
role permissions. Check startup logs if an invocation fails after deployment.

## 6. Optional: enable real ticket writes

Skip this entire section for fixture-only teaching. You need:

1. A working Meridian **HTTPS** URL reachable from AWS, including `/api/v1`.
2. A key minted by that same Meridian instance, with the selected analyst's
   scope and a non-empty `learnerId`. Use `/me` to verify it on that instance.
3. A Secrets Manager secret in the runtime's region. In the AWS console, create
   an **Other type of secret**, choose **Plaintext**, and store just the API key
   text, not JSON. Use the default Secrets Manager KMS key for this example.
   Never paste keys into source, Docker build args, CLI history, or this guide.
4. An administrator adds this statement to the execution role's policy,
   substituting the **exact secret ARN**:

```json
{
  "Effect": "Allow",
  "Action": "secretsmanager:GetSecretValue",
  "Resource": "arn:aws:secretsmanager:REGION:ACCOUNT:secret:YOUR_SECRET-ABC123"
}
```

If using a customer-managed KMS key, also grant `kms:Decrypt` on that exact key
and allow the role in its key policy. The shipped execution policy grants no
secret access by default.

Set the URL and secret **ARN**, not its value, in Runtime configuration:

```bash
export MERIDIAN_BASE_URL="https://YOUR-MERIDIAN-HOST/api/v1"
export MERIDIAN_API_KEY_SECRET_ARN="arn:aws:secretsmanager:REGION:ACCOUNT:secret:YOUR_SECRET-ABC123"

aws bedrock-agentcore-control update-agent-runtime \
  --agent-runtime-id "$AGENT_RUNTIME_ID" \
  --agent-runtime-artifact "{\"containerConfiguration\":{\"containerUri\":\"$IMAGE_URI\"}}" \
  --role-arn "$EXECUTION_ROLE_ARN" \
  --network-configuration '{"networkMode":"PUBLIC"}' \
  --protocol-configuration '{"serverProtocol":"MCP"}' \
  --environment-variables "{\"MERIDIAN_ANALYST\":\"a\",\"MERIDIAN_BASE_URL\":\"$MERIDIAN_BASE_URL\",\"MERIDIAN_API_KEY_SECRET_ARN\":\"$MERIDIAN_API_KEY_SECRET_ARN\"}"
```

Wait for `READY` again. The DEFAULT endpoint follows the latest version.
Run the smoke client in a **new process/session**; it will now list
`create_ticket` too, but still does not invoke it.

The key is fetched at startup, and failures fail startup explicitly. Existing
warm sessions can retain an earlier key/configuration; after rotation or an
update, start new sessions and allow old sessions to expire.
`MERIDIAN_API_KEY` alone does not enable writes in this adapter.
Deliberate failure simulation is **off** in the hosted server.

When calling `create_ticket`, reuse one `idem_key` for the same logical write
across retries; choose a fresh key only for a new operation. The same bounded
Tenacity retry policy and backend identity checks apply. The existing Meridian
endpoint still has the documented concurrency/crash limitations; deploying it
does not upgrade its idempotency guarantees. A write creates a real ticket.

For a private Meridian API, use an AgentCore VPC network configuration with
appropriate subnet/security-group access and Secrets Manager connectivity
(VPC endpoint or NAT). Do not expose Postgres publicly to make this work.

To disable writes, update the runtime with the step-4 environment map containing
only `MERIDIAN_ANALYST`, then start a new session.

## 7. Clean up after the demo

Run cleanup separately even if deployment or testing failed. Only remove the
resources created for this demo; confirm IDs/account/region first.

```bash
aws bedrock-agentcore-control delete-agent-runtime \
  --agent-runtime-id "$AGENT_RUNTIME_ID"
# Check get-agent-runtime until deletion completes (eventually ResourceNotFound).
```

Then delete the dedicated ECR repository in the console, including its demo
images. An IAM administrator can remove the execution role after removing its
inline policies, and revoke the temporary deployer/invoker permissions. Delete
the optional secret with a recovery window if it was created only for this demo.
CloudWatch logs remain until deleted or their retention expires; set retention
or remove the dedicated log group. Never delete an existing shared resource.

## References and validation boundary

- [AWS Runtime MCP contract](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-mcp-protocol-contract.html)
- [AWS execution-role permissions and trust](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-permissions.html)
- [IAM default versus JWT authentication](https://docs.aws.amazon.com/bedrock-agentcore/latest/devguide/runtime-oauth.html)
- [InvokeAgentRuntime API](https://docs.aws.amazon.com/bedrock-agentcore/latest/APIReference/API_InvokeAgentRuntime.html)

The package can be validated locally with pytest, an ARM64 container build,
`/ping`, and real MCP-over-HTTP calls without AWS credentials. Actual account
permissions, ECR push, and managed Runtime startup must be verified when you
deploy; preparing this package does not provision or validate AWS resources.
