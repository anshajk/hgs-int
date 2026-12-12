#!/usr/bin/env bash
# Learner AWS Sandbox Stack — zero IAM admin permissions required.
#
# Designed for instructor-provisioned AWS sandbox accounts where the 3 workload
# roles (MeridianConsoleEC2Role, MeridianTriageRuntimeRole, MeridianMcpRuntimeRole)
# were pre-created once by the instructor (`./aws_stack.sh bootstrap-iam`).
#
# Commands:
#   ./learner_aws_stack.sh preflight   # verify AWS creds, pre-provisioned roles, Docker & Bedrock model
#   ./learner_aws_stack.sh up          # deploy Meridian (EC2 + CloudFront HTTPS) + both AgentCore Runtimes
#   ./learner_aws_stack.sh status      # print live HTTPS URLs and Runtime ARNs
#   ./learner_aws_stack.sh verify      # run end-to-end HTTPS + FastMCP + Triage Agent smoke tests
#   ./learner_aws_stack.sh down        # tear down all resources created for your LEARNER_ID
#
# Optional env vars:
#   LEARNER_ID=alice                   # isolates resources when sharing a sandbox account (default: sandbox)
#   MODEL_ID=us.amazon.nova-2-lite-v1:0
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
CODEBASE_DIR="$(cd "$HERE/../.." && pwd)"

# Auto-load codebase/aws.env if the instructor distributed credentials via aws.env
if [[ -z "${AWS_ACCESS_KEY_ID:-}" && -z "${AWS_PROFILE:-}" && -f "$CODEBASE_DIR/aws.env" ]]; then
  while IFS='=' read -r k v || [[ -n "${k:-}" ]]; do
    k="${k%$'\r'}"
    v="${v%$'\r'}"
    k="${k#export }"
    k="${k// /}"
    [[ -z "$k" || "$k" == \#* ]] && continue
    v="${v%\"}"
    v="${v#\"}"
    v="${v%\'}"
    v="${v#\'}"
    case "$k" in
      AWS_ACCESS_KEY_ID|AWS_SECRET_ACCESS_KEY|AWS_SESSION_TOKEN|AWS_DEFAULT_REGION|AWS_REGION|BEDROCK_REGION)
        export "$k=$v"
        ;;
    esac
  done < "$CODEBASE_DIR/aws.env"
fi

export AWS_REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-${BEDROCK_REGION:-us-east-1}}}"
export AWS_DEFAULT_REGION="$AWS_REGION"
export AWS_PAGER=""

RAW_LEARNER="${LEARNER_ID:-sandbox}"
SAFE_ID="$(python3 -c 'import re,sys; s=re.sub(r"[^a-z0-9]", "", sys.argv[1].lower())[:16]; print(s or "sandbox")' "$RAW_LEARNER")"
STATE_FILE="$HERE/.aws_learner_state_${SAFE_ID}.json"

PROJECT_TAG="meridian-learner-${SAFE_ID}"
EC2_ROLE_NAME="MeridianConsoleEC2Role"
EC2_ROLE_PROFILE="MeridianConsoleInstanceProfile"
TRIAGE_ROLE_NAME="MeridianTriageRuntimeRole"
MCP_ROLE_NAME="MeridianMcpRuntimeRole"

ECR_REPO="meridian-mcp-${SAFE_ID}"
SG_NAME="meridian-${SAFE_ID}-cf-sg"
TRIAGE_RUNTIME_NAME="meridian_triage_${SAFE_ID}"
MCP_RUNTIME_NAME="meridian_mcp_${SAFE_ID}"
SECRET_A_NAME="meridian/${SAFE_ID}/api-key-a"
SECRET_B_NAME="meridian/${SAFE_ID}/api-key-b"

CF_CACHE_DISABLED_ID="4135ea2d-6df8-44a3-9df3-4b5a84be39ad"
CF_ALL_VIEWER_ID="216adef6-5c7f-47e4-b989-5492eafa07d3"

log() { echo -e "\n\033[1;34m==> $*\033[0m"; }
warn() { echo -e "\033[1;33m    [note] $*\033[0m"; }

state_get() {
  python3 - "$STATE_FILE" "$1" <<'PY'
import json, pathlib, sys
p = pathlib.Path(sys.argv[1])
if not p.exists():
    sys.exit(0)
val = json.loads(p.read_text()).get(sys.argv[2], "")
if val is not None:
    print(val)
PY
}

state_set() {
  python3 - "$STATE_FILE" "$1" "$2" <<'PY'
import json, os, pathlib, sys
p = pathlib.Path(sys.argv[1])
data = json.loads(p.read_text()) if p.exists() else {}
data[sys.argv[2]] = sys.argv[3]
p.write_text(json.dumps(data, indent=2) + "\n")
os.chmod(p, 0o600)
PY
}

init_learner_context() {
  if ! ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text 2>/dev/null)"; then
    echo "!! AWS credentials are missing or expired." >&2
    echo "   Load your instructor-provided credentials (codebase/aws.env, export AWS_ACCESS_KEY_ID/..., or aws sso login)." >&2
    exit 1
  fi
  CALLER_ARN="$(aws sts get-caller-identity --query Arn --output text)"
  S3_BUCKET="meridian-${SAFE_ID}-${ACCOUNT_ID}-${AWS_REGION}"
  TRIAGE_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${TRIAGE_ROLE_NAME}"
  MCP_ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${MCP_ROLE_NAME}"
}

resolve_working_model_id() {
  local requested="${MODEL_ID:-us.anthropic.claude-haiku-4-5-20251001-v1:0}"
  if aws bedrock-runtime converse --region "$AWS_REGION" \
      --model-id "$requested" \
      --messages '[{"role":"user","content":[{"text":"ok"}]}]' \
      --inference-config '{"maxTokens":4}' >/dev/null 2>&1; then
    RESOLVED_MODEL_ID="$requested"
    return 0
  fi

  local fallback="us.amazon.nova-2-lite-v1:0"
  if [[ "$requested" != "$fallback" ]] && aws bedrock-runtime converse --region "$AWS_REGION" \
      --model-id "$fallback" \
      --messages '[{"role":"user","content":[{"text":"ok"}]}]' \
      --inference-config '{"maxTokens":4}' >/dev/null 2>&1; then
    warn "Model '$requested' is not activated in this sandbox account; auto-switching to '$fallback'."
    RESOLVED_MODEL_ID="$fallback"
    return 0
  fi

  echo "!! Neither '$requested' nor fallback '$fallback' could be invoked on Bedrock in $AWS_REGION." >&2
  echo "   Ask your instructor to verify Bedrock permissions / model access in this sandbox." >&2
  return 1
}

cmd_preflight() {
  init_learner_context
  log "Learner Sandbox Preflight (LEARNER_ID=${SAFE_ID}, region=${AWS_REGION})"
  echo "  ✓ Caller identity : $CALLER_ARN"
  echo "  ✓ AWS account     : $ACCOUNT_ID"

  local missing=0
  for rname in "$EC2_ROLE_NAME" "$TRIAGE_ROLE_NAME" "$MCP_ROLE_NAME"; do
    if OUT="$(aws iam get-role --role-name "$rname" 2>&1)"; then
      echo "  ✓ Pre-provisioned role found: $rname"
    elif [[ "$OUT" == *"NoSuchEntity"* ]]; then
      echo "  ✗ Missing role: $rname" >&2
      missing=1
    else
      warn "Could not inspect $rname (iam:GetRole restricted); will pass role directly during deploy."
    fi
  done
  if OUT="$(aws iam get-instance-profile --instance-profile-name "$EC2_ROLE_PROFILE" 2>&1)"; then
    echo "  ✓ Pre-provisioned instance profile found: $EC2_ROLE_PROFILE"
  elif [[ "$OUT" == *"NoSuchEntity"* ]]; then
    echo "  ✗ Missing instance profile: $EC2_ROLE_PROFILE" >&2
    missing=1
  fi
  if [[ "$missing" -eq 1 ]]; then
    warn "Workload IAM roles not yet created in account $ACCOUNT_ID — attempting automatic one-time bootstrap …"
    if "$HERE/aws_stack.sh" bootstrap-iam; then
      echo "  ✓ Bootstrapped workload roles automatically in account $ACCOUNT_ID"
    else
      echo "!! Could not create IAM workload roles in sandbox account $ACCOUNT_ID (iam:CreateRole restricted)." >&2
      echo "   Note: Full AWS stack deployment is an OPTIONAL stretch / instructor demo." >&2
      echo "   For Day 7 & Day 9 labs, keep Meridian on localhost:3100 and run the local scripts against Bedrock." >&2
      exit 1
    fi
  fi

  DOCKER_SOCK="${DOCKER_HOST:-}"
  if [[ -z "$DOCKER_SOCK" ]] && docker context inspect orbstack >/dev/null 2>&1; then
    DOCKER_SOCK="$(docker context inspect orbstack --format '{{.Endpoints.docker.Host}}')"
  fi
  if ! DOCKER_HOST="$DOCKER_SOCK" docker info >/dev/null 2>&1; then
    echo "!! Docker Desktop / OrbStack is not running locally. Start Docker first." >&2
    exit 1
  fi
  echo "  ✓ Local Docker daemon is running"

  resolve_working_model_id
  echo "  ✓ Bedrock model verified: $RESOLVED_MODEL_ID"
  echo -e "\nPreflight PASSED — ready to run: $0 up"
}

put_secret() {
  local name="$1" value="$2" arn
  if arn="$(aws secretsmanager describe-secret --secret-id "$name" --region "$AWS_REGION" --query ARN --output text 2>/dev/null)"; then
    aws secretsmanager restore-secret --secret-id "$name" --region "$AWS_REGION" >/dev/null 2>&1 || true
    aws secretsmanager put-secret-value --secret-id "$name" --region "$AWS_REGION" --secret-string "$value" >/dev/null
  else
    arn="$(aws secretsmanager create-secret --name "$name" --region "$AWS_REGION" \
      --description "Meridian learner ($SAFE_ID) API key ($name)" \
      --secret-string "$value" \
      --tags Key=Project,Value="$PROJECT_TAG" \
      --query ARN --output text)"
  fi
  echo "$arn"
}

wait_runtime_ready() {
  local runtime_id="$1" status failure
  for _ in $(seq 1 60); do
    status="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$runtime_id" --region "$AWS_REGION" --query status --output text)"
    if [[ "$status" == "READY" ]]; then
      echo "    runtime $runtime_id is READY"
      return 0
    fi
    if [[ "$status" == *FAILED* ]]; then
      failure="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$runtime_id" --region "$AWS_REGION" --query failureReason --output text)"
      echo "!! runtime $runtime_id failed ($status): $failure" >&2
      return 1
    fi
    echo "    runtime $runtime_id status=$status …"
    sleep 5
  done
  echo "!! timed out waiting for runtime $runtime_id" >&2
  return 1
}

cmd_up() {
  cmd_preflight
  state_set model_id "$RESOLVED_MODEL_ID"

  log "1/7 Ensuring private S3 staging bucket ($S3_BUCKET) + uploading clean codebase archive"
  if ! aws s3api head-bucket --bucket "$S3_BUCKET" >/dev/null 2>&1; then
    if [[ "$AWS_REGION" == "us-east-1" ]]; then
      aws s3api create-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION" >/dev/null
    else
      aws s3api create-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION" \
        --create-bucket-configuration "LocationConstraint=${AWS_REGION}" >/dev/null
    fi
  fi
  aws s3api put-public-access-block --bucket "$S3_BUCKET" \
    --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
  aws s3api put-bucket-tagging --bucket "$S3_BUCKET" \
    --tagging "TagSet=[{Key=Project,Value=$PROJECT_TAG}]"

  TMP_WORK="$(mktemp -d)"
  trap 'rm -rf "$TMP_WORK"' EXIT

  COPYFILE_DISABLE=1 tar -czf "$TMP_WORK/codebase.tar.gz" \
    --exclude='.git' \
    --exclude='.env' \
    --exclude='.env.*' \
    --exclude='.envrc' \
    --exclude='aws.env' \
    --exclude='analyst_keys.txt' \
    --exclude='ANALYST_KEYS.txt' \
    --exclude='.aws_stack_state.json' \
    --exclude='.aws_learner_state*.json' \
    --exclude='*.local.json' \
    --exclude='.last-url' \
    --exclude='.last-token' \
    --exclude='node_modules' \
    --exclude='.next' \
    --exclude='.venv' \
    --exclude='__pycache__' \
    --exclude='.pytest_cache' \
    -C "$CODEBASE_DIR" .

  aws s3 cp "$TMP_WORK/codebase.tar.gz" "s3://${S3_BUCKET}/meridian-console/codebase.tar.gz" --only-show-errors
  aws s3 cp "$HERE/ec2_hardened_bootstrap.sh" "s3://${S3_BUCKET}/meridian-console/ec2_hardened_bootstrap.sh" --only-show-errors

  ORIGIN_SECRET="$(state_get origin_verify_secret)"
  if [[ -z "$ORIGIN_SECRET" ]]; then
    ORIGIN_SECRET="$(openssl rand -hex 24)"
    state_set origin_verify_secret "$ORIGIN_SECRET"
  fi

  log "2/7 Provisioning CloudFront-restricted Security Group + t4g.small EC2 instance (SSM, zero SSH)"
  VPC_ID="${MERIDIAN_VPC_ID:-$(aws ec2 describe-vpcs --region "$AWS_REGION" --filters Name=is-default,Values=true --query 'Vpcs[0].VpcId' --output text)}"
  if [[ -z "$VPC_ID" || "$VPC_ID" == "None" ]]; then
    # Fallback: pick the first available VPC in the sandbox if Default VPC was replaced
    VPC_ID="$(aws ec2 describe-vpcs --region "$AWS_REGION" --query 'Vpcs[0].VpcId' --output text)"
  fi
  if [[ -z "$VPC_ID" || "$VPC_ID" == "None" ]]; then
    echo "!! No VPC found in $AWS_REGION. Set MERIDIAN_VPC_ID and MERIDIAN_SUBNET_ID." >&2
    exit 1
  fi

  CF_PL_ID="$(aws ec2 describe-managed-prefix-lists --region "$AWS_REGION" \
    --filters Name=prefix-list-name,Values=com.amazonaws.global.cloudfront.origin-facing \
    --query 'PrefixLists[0].PrefixListId' --output text)"

  SG_ID="$(state_get sg_id)"
  if [[ -z "$SG_ID" ]] || ! aws ec2 describe-security-groups --region "$AWS_REGION" --group-ids "$SG_ID" >/dev/null 2>&1; then
    SG_ID="$(aws ec2 describe-security-groups --region "$AWS_REGION" \
      --filters "Name=vpc-id,Values=$VPC_ID" "Name=group-name,Values=$SG_NAME" \
      --query 'SecurityGroups[0].GroupId' --output text)"
    if [[ -z "$SG_ID" || "$SG_ID" == "None" ]]; then
      SG_ID="$(aws ec2 create-security-group --region "$AWS_REGION" \
        --vpc-id "$VPC_ID" --group-name "$SG_NAME" \
        --description "Meridian learner ($SAFE_ID): TCP 3100 from CloudFront only" \
        --tag-specifications "ResourceType=security-group,Tags=[{Key=Project,Value=$PROJECT_TAG},{Key=Name,Value=$SG_NAME}]" \
        --query GroupId --output text)"
      aws ec2 authorize-security-group-ingress --region "$AWS_REGION" \
        --group-id "$SG_ID" \
        --ip-permissions "IpProtocol=tcp,FromPort=3100,ToPort=3100,PrefixListIds=[{PrefixListId=$CF_PL_ID,Description=CloudFront-only}]" >/dev/null
    fi
    state_set sg_id "$SG_ID"
  fi

  INSTANCE_ID="$(state_get instance_id)"
  INSTANCE_STATE=""
  if [[ -n "$INSTANCE_ID" ]]; then
    INSTANCE_STATE="$(aws ec2 describe-instances --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" \
      --query 'Reservations[0].Instances[0].State.Name' --output text 2>/dev/null || true)"
  fi
  if [[ -z "$INSTANCE_ID" || "$INSTANCE_STATE" == "terminated" || "$INSTANCE_STATE" == "shutting-down" || "$INSTANCE_STATE" == "None" || -z "$INSTANCE_STATE" ]]; then
    AMI_ID="$(aws ssm get-parameters --region "$AWS_REGION" \
      --names /aws/service/ami-amazon-linux-latest/al2023-ami-kernel-default-arm64 \
      --query 'Parameters[0].Value' --output text)"
    SUBNET_ID="${MERIDIAN_SUBNET_ID:-$(aws ec2 describe-subnets --region "$AWS_REGION" \
      --filters "Name=vpc-id,Values=$VPC_ID" \
      --query 'Subnets[?MapPublicIpOnLaunch==`true`] | [0].SubnetId' --output text)}"
    if [[ -z "$SUBNET_ID" || "$SUBNET_ID" == "None" ]]; then
      SUBNET_ID="$(aws ec2 describe-subnets --region "$AWS_REGION" \
        --filters "Name=vpc-id,Values=$VPC_ID" \
        --query 'Subnets[0].SubnetId' --output text)"
    fi

    cat > "$TMP_WORK/userdata.sh" <<USERDATA
#!/bin/bash
set -euxo pipefail
exec > >(tee /var/log/meridian-bootstrap.log | logger -t meridian-bootstrap -s 2>/dev/console) 2>&1
aws s3 cp "s3://${S3_BUCKET}/meridian-console/ec2_hardened_bootstrap.sh" /opt/ec2_hardened_bootstrap.sh
chmod +x /opt/ec2_hardened_bootstrap.sh
/opt/ec2_hardened_bootstrap.sh "${S3_BUCKET}" "meridian-console/codebase.tar.gz" "${ORIGIN_SECRET}"
USERDATA

    INSTANCE_ID="$(aws ec2 run-instances --region "$AWS_REGION" \
      --image-id "$AMI_ID" \
      --instance-type t4g.small \
      --subnet-id "$SUBNET_ID" \
      --associate-public-ip-address \
      --security-group-ids "$SG_ID" \
      --iam-instance-profile "Name=$EC2_ROLE_PROFILE" \
      --metadata-options "HttpTokens=required,HttpEndpoint=enabled" \
      --block-device-mappings 'DeviceName=/dev/xvda,Ebs={VolumeSize=20,VolumeType=gp3,Encrypted=true,DeleteOnTermination=true}' \
      --user-data "file://$TMP_WORK/userdata.sh" \
      --tag-specifications \
        "ResourceType=instance,Tags=[{Key=Name,Value=meridian-console-${SAFE_ID}},{Key=Project,Value=$PROJECT_TAG}]" \
        "ResourceType=volume,Tags=[{Key=Name,Value=meridian-console-${SAFE_ID}-root},{Key=Project,Value=$PROJECT_TAG}]" \
      --query 'Instances[0].InstanceId' --output text)"
    state_set instance_id "$INSTANCE_ID"
  elif [[ "$INSTANCE_STATE" == "stopped" ]]; then
    aws ec2 start-instances --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" >/dev/null
  fi

  aws ec2 wait instance-running --region "$AWS_REGION" --instance-ids "$INSTANCE_ID"
  EC2_PUBLIC_DNS="$(aws ec2 describe-instances --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" \
    --query 'Reservations[0].Instances[0].PublicDnsName' --output text)"
  state_set ec2_public_dns "$EC2_PUBLIC_DNS"
  echo "    EC2 running: $INSTANCE_ID ($EC2_PUBLIC_DNS)"

  log "3/7 Creating/updating CloudFront HTTPS distribution in parallel with EC2 bootstrap"
  CF_ID="$(state_get cloudfront_id)"
  python3 - "$TMP_WORK/cf-config.json" "$EC2_PUBLIC_DNS" "$ORIGIN_SECRET" "$CF_CACHE_DISABLED_ID" "$CF_ALL_VIEWER_ID" "$SAFE_ID" <<'PY'
import json, sys, uuid
out_path, origin_dns, origin_secret, cache_id, req_id, safe_id = sys.argv[1:7]
cfg = {
    "CallerReference": f"meridian-{safe_id}-{uuid.uuid4().hex[:10]}",
    "Comment": f"Meridian Ops Console & API ({safe_id})",
    "Enabled": True,
    "HttpVersion": "http2",
    "IsIPV6Enabled": True,
    "PriceClass": "PriceClass_100",
    "Origins": {
        "Quantity": 1,
        "Items": [{
            "Id": "meridian-ec2-origin",
            "DomainName": origin_dns,
            "CustomHeaders": {
                "Quantity": 1,
                "Items": [{"HeaderName": "X-Origin-Verify", "HeaderValue": origin_secret}],
            },
            "CustomOriginConfig": {
                "HTTPPort": 3100,
                "HTTPSPort": 443,
                "OriginProtocolPolicy": "http-only",
                "OriginSslProtocols": {"Quantity": 1, "Items": ["TLSv1.2"]},
                "OriginReadTimeout": 60,
                "OriginKeepaliveTimeout": 5,
            },
        }],
    },
    "DefaultCacheBehavior": {
        "TargetOriginId": "meridian-ec2-origin",
        "ViewerProtocolPolicy": "redirect-to-https",
        "AllowedMethods": {
            "Quantity": 7,
            "Items": ["GET", "HEAD", "OPTIONS", "PUT", "POST", "PATCH", "DELETE"],
            "CachedMethods": {"Quantity": 2, "Items": ["GET", "HEAD"]},
        },
        "Compress": True,
        "CachePolicyId": cache_id,
        "OriginRequestPolicyId": req_id,
    },
}
with open(out_path, "w") as f:
    json.dump(cfg, f, indent=2)
PY

  if [[ -z "$CF_ID" ]] || ! aws cloudfront get-distribution --id "$CF_ID" >/dev/null 2>&1; then
    CF_OUT="$(aws cloudfront create-distribution --distribution-config "file://$TMP_WORK/cf-config.json")"
    CF_ID="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["Distribution"]["Id"])' <<<"$CF_OUT")"
    CF_DOMAIN="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["Distribution"]["DomainName"])' <<<"$CF_OUT")"
    CF_ARN="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["Distribution"]["ARN"])' <<<"$CF_OUT")"
    aws cloudfront tag-resource --resource "$CF_ARN" --tags "Items=[{Key=Project,Value=$PROJECT_TAG}]" >/dev/null 2>&1 || true
    state_set cloudfront_id "$CF_ID"
    state_set cloudfront_domain "$CF_DOMAIN"
  else
    python3 - "$CF_ID" "$EC2_PUBLIC_DNS" "$ORIGIN_SECRET" "$TMP_WORK/cf-update.json" <<'PY'
import json, subprocess, sys
cf_id, origin_dns, secret, out_path = sys.argv[1:5]
raw = json.loads(subprocess.check_output(["aws", "cloudfront", "get-distribution-config", "--id", cf_id, "--output", "json"]))
etag = raw["ETag"]
cfg = raw["DistributionConfig"]
item = cfg["Origins"]["Items"][0]
changed = (item["DomainName"] != origin_dns)
item["DomainName"] = origin_dns
item["CustomHeaders"] = {"Quantity": 1, "Items": [{"HeaderName": "X-Origin-Verify", "HeaderValue": secret}]}
if changed:
    with open(out_path, "w") as f:
        json.dump(cfg, f)
    subprocess.check_call(["aws", "cloudfront", "update-distribution", "--id", cf_id, "--if-match", etag, "--distribution-config", f"file://{out_path}"], stdout=subprocess.DEVNULL)
PY
    CF_DOMAIN="$(aws cloudfront get-distribution --id "$CF_ID" --query 'Distribution.DomainName' --output text)"
    state_set cloudfront_domain "$CF_DOMAIN"
  fi
  CONSOLE_URL="https://${CF_DOMAIN}"
  API_BASE_URL="https://${CF_DOMAIN}/api/v1"
  state_set console_url "$CONSOLE_URL"
  state_set api_base_url "$API_BASE_URL"
  echo "    CloudFront distribution: $CF_ID ($CONSOLE_URL)"

  log "4/7 Packaging Triage Agent (ARM64 CodeZip) + pushing FastMCP ARM64 container to ECR"
  mkdir -p "$TMP_WORK/triage_pkg"
  uv pip install \
    --python-platform aarch64-manylinux2014 \
    --python-version 3.12 \
    --target "$TMP_WORK/triage_pkg" \
    --only-binary=:all: \
    --quiet \
    bedrock-agentcore boto3
  cp "$CODEBASE_DIR/labs/build/demo/deploy/agentcore/app.py" "$TMP_WORK/triage_pkg/app.py"
  chmod -R u=rwX,go=rX "$TMP_WORK/triage_pkg"
  (cd "$TMP_WORK/triage_pkg" && zip -qr "$TMP_WORK/triage_deployment.zip" .)
  aws s3 cp "$TMP_WORK/triage_deployment.zip" "s3://${S3_BUCKET}/${TRIAGE_RUNTIME_NAME}/deployment_package.zip" --only-show-errors

  REGISTRY="${ACCOUNT_ID}.dkr.ecr.${AWS_REGION}.amazonaws.com"
  IMAGE_TAG="v$(date -u +%Y%m%d%H%M%S)"
  IMAGE_URI="${REGISTRY}/${ECR_REPO}:${IMAGE_TAG}"
  if ! aws ecr describe-repositories --repository-names "$ECR_REPO" --region "$AWS_REGION" >/dev/null 2>&1; then
    aws ecr create-repository --repository-name "$ECR_REPO" --region "$AWS_REGION" \
      --image-scanning-configuration scanOnPush=true \
      --tags Key=Project,Value="$PROJECT_TAG" >/dev/null
  fi
  DOCKER_CFG="$TMP_WORK/docker-cfg"
  mkdir -p "$DOCKER_CFG"
  printf '{"auths":{}}\n' > "$DOCKER_CFG/config.json"
  [[ -d "$HOME/.docker/cli-plugins" ]] && ln -s "$HOME/.docker/cli-plugins" "$DOCKER_CFG/cli-plugins"
  DOCKER_SOCK="${DOCKER_HOST:-}"
  if [[ -z "$DOCKER_SOCK" ]] && docker context inspect orbstack >/dev/null 2>&1; then
    DOCKER_SOCK="$(docker context inspect orbstack --format '{{.Endpoints.docker.Host}}')"
  fi
  aws ecr get-login-password --region "$AWS_REGION" \
    | DOCKER_CONFIG="$DOCKER_CFG" DOCKER_HOST="$DOCKER_SOCK" docker login --username AWS --password-stdin "$REGISTRY" >/dev/null
  for base_img in "ghcr.io/astral-sh/uv:0.7.19" "python:3.12-slim"; do
    if ! DOCKER_CONFIG="$DOCKER_CFG" DOCKER_HOST="$DOCKER_SOCK" docker image inspect "$base_img" >/dev/null 2>&1; then
      for _try in 1 2 3; do
        DOCKER_CONFIG="$DOCKER_CFG" DOCKER_HOST="$DOCKER_SOCK" docker pull --platform linux/arm64 "$base_img" && break
        sleep 2
      done
    fi
  done
  DOCKER_CONFIG="$DOCKER_CFG" DOCKER_HOST="$DOCKER_SOCK" docker buildx build \
    --platform linux/arm64 \
    --pull=false \
    --provenance=false \
    --tag "$IMAGE_URI" \
    --load \
    "$CODEBASE_DIR/labs/integrate/fastmcp_intro"
  DOCKER_CONFIG="$DOCKER_CFG" DOCKER_HOST="$DOCKER_SOCK" docker push "$IMAGE_URI"
  state_set mcp_image_uri "$IMAGE_URI"

  log "5/7 Waiting for EC2 SSM bootstrap to complete + storing minted Meridian keys in Secrets Manager"
  for _ in $(seq 1 60); do
    SSM_PING="$(aws ssm describe-instance-information --region "$AWS_REGION" \
      --filters "Key=InstanceIds,Values=$INSTANCE_ID" \
      --query 'InstanceInformationList[0].PingStatus' --output text 2>/dev/null || true)"
    [[ "$SSM_PING" == "Online" ]] && break
    sleep 5
  done

  for attempt in $(seq 1 90); do
    CMD_ID="$(aws ssm send-command --region "$AWS_REGION" \
      --instance-ids "$INSTANCE_ID" \
      --document-name "AWS-RunShellScript" \
      --parameters 'commands=["if [ -f /var/run/meridian-bootstrap.done ]; then echo READY; elif ! pgrep -f ec2_hardened_bootstrap.sh >/dev/null && [ -f /var/log/meridian-bootstrap.log ]; then echo CHECK; else echo RUNNING; fi"]' \
      --query 'Command.CommandId' --output text)"
    sleep 3
    BOOT_STATE="$(aws ssm get-command-invocation --region "$AWS_REGION" \
      --command-id "$CMD_ID" --instance-id "$INSTANCE_ID" \
      --query 'StandardOutputContent' --output text 2>/dev/null | tr -d '[:space:]' || true)"
    if [[ "$BOOT_STATE" == "READY" ]]; then
      echo "    EC2 Meridian service + Postgres seed are READY"
      break
    fi
    if [[ "$BOOT_STATE" == "CHECK" && "$attempt" -gt 4 ]]; then
      LOG_CMD="$(aws ssm send-command --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" \
        --document-name "AWS-RunShellScript" \
        --parameters 'commands=["tail -n 50 /var/log/meridian-bootstrap.log"]' \
        --query 'Command.CommandId' --output text)"
      sleep 3
      aws ssm get-command-invocation --region "$AWS_REGION" --command-id "$LOG_CMD" --instance-id "$INSTANCE_ID" \
        --query 'StandardOutputContent' --output text >&2 || true
      echo "!! EC2 bootstrap exited without completion marker" >&2
      exit 1
    fi
    echo "    EC2 bootstrap still running (attempt $attempt) …"
    sleep 8
  done

  KEY_CMD="$(aws ssm send-command --region "$AWS_REGION" \
    --instance-ids "$INSTANCE_ID" \
    --document-name "AWS-RunShellScript" \
    --parameters 'commands=["cat /opt/meridian/ANALYST_KEYS.txt"]' \
    --query 'Command.CommandId' --output text)"
  sleep 3
  KEYS_RAW="$(aws ssm get-command-invocation --region "$AWS_REGION" \
    --command-id "$KEY_CMD" --instance-id "$INSTANCE_ID" \
    --query 'StandardOutputContent' --output text)"

  KEY_A="$(python3 -c 'import re,sys; keys=re.findall(r"mrdn_[0-9a-f]{32}", sys.stdin.read()); assert len(keys)>=2; print(keys[0])' <<<"$KEYS_RAW")"
  KEY_B="$(python3 -c 'import re,sys; keys=re.findall(r"mrdn_[0-9a-f]{32}", sys.stdin.read()); assert len(keys)>=2; print(keys[1])' <<<"$KEYS_RAW")"

  SECRET_A_ARN="$(put_secret "$SECRET_A_NAME" "$KEY_A")"
  SECRET_B_ARN="$(put_secret "$SECRET_B_NAME" "$KEY_B")"
  state_set secret_a_arn "$SECRET_A_ARN"
  state_set secret_b_arn "$SECRET_B_ARN"

  log "6/7 Waiting for CloudFront HTTPS distribution ($CF_ID) to finish deploying"
  aws cloudfront wait distribution-deployed --id "$CF_ID"
  for _ in $(seq 1 24); do
    if curl -fsS "${API_BASE_URL}/health" >/dev/null 2>&1; then
      break
    fi
    sleep 5
  done
  echo "    HTTPS health check passed: $(curl -fsS "${API_BASE_URL}/health")"

  log "7/7 Deploying/updating both AgentCore Runtimes ($TRIAGE_RUNTIME_NAME + $MCP_RUNTIME_NAME)"
  TRIAGE_ID="$(state_get triage_runtime_id)"
  if [[ -z "$TRIAGE_ID" ]]; then
    TRIAGE_ID="$(aws bedrock-agentcore-control list-agent-runtimes --region "$AWS_REGION" \
      --query "agentRuntimes[?agentRuntimeName=='${TRIAGE_RUNTIME_NAME}'].agentRuntimeId | [0]" --output text)"
    [[ "$TRIAGE_ID" == "None" ]] && TRIAGE_ID=""
  fi
  TRIAGE_ARTIFACT="{\"codeConfiguration\":{\"code\":{\"s3\":{\"bucket\":\"${S3_BUCKET}\",\"prefix\":\"${TRIAGE_RUNTIME_NAME}/deployment_package.zip\"}},\"runtime\":\"PYTHON_3_12\",\"entryPoint\":[\"app.py\"]}}"
  TRIAGE_ENV="{\"MERIDIAN_BASE_URL\":\"${API_BASE_URL}\",\"MERIDIAN_API_KEY_SECRET_ARN\":\"${SECRET_A_ARN}\",\"MODEL_ID\":\"${RESOLVED_MODEL_ID}\"}"
  if [[ -z "$TRIAGE_ID" ]]; then
    TRIAGE_OUT="$(aws bedrock-agentcore-control create-agent-runtime --region "$AWS_REGION" \
      --agent-runtime-name "$TRIAGE_RUNTIME_NAME" \
      --agent-runtime-artifact "$TRIAGE_ARTIFACT" \
      --role-arn "$TRIAGE_ROLE_ARN" \
      --network-configuration '{"networkMode":"PUBLIC"}' \
      --protocol-configuration '{"serverProtocol":"HTTP"}' \
      --lifecycle-configuration '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}' \
      --environment-variables "$TRIAGE_ENV" \
      --tags "Project=$PROJECT_TAG")"
    TRIAGE_ID="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["agentRuntimeId"])' <<<"$TRIAGE_OUT")"
  else
    aws bedrock-agentcore-control update-agent-runtime --region "$AWS_REGION" \
      --agent-runtime-id "$TRIAGE_ID" \
      --agent-runtime-artifact "$TRIAGE_ARTIFACT" \
      --role-arn "$TRIAGE_ROLE_ARN" \
      --network-configuration '{"networkMode":"PUBLIC"}' \
      --protocol-configuration '{"serverProtocol":"HTTP"}' \
      --lifecycle-configuration '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}' \
      --environment-variables "$TRIAGE_ENV" >/dev/null
  fi
  TRIAGE_ARN="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$TRIAGE_ID" --region "$AWS_REGION" --query agentRuntimeArn --output text)"
  state_set triage_runtime_id "$TRIAGE_ID"
  state_set triage_runtime_arn "$TRIAGE_ARN"

  MCP_ID="$(state_get mcp_runtime_id)"
  if [[ -z "$MCP_ID" ]]; then
    MCP_ID="$(aws bedrock-agentcore-control list-agent-runtimes --region "$AWS_REGION" \
      --query "agentRuntimes[?agentRuntimeName=='${MCP_RUNTIME_NAME}'].agentRuntimeId | [0]" --output text)"
    [[ "$MCP_ID" == "None" ]] && MCP_ID=""
  fi
  MCP_ARTIFACT="{\"containerConfiguration\":{\"containerUri\":\"${IMAGE_URI}\"}}"
  MCP_ENV="{\"MERIDIAN_ANALYST\":\"a\",\"MERIDIAN_BASE_URL\":\"${API_BASE_URL}\",\"MERIDIAN_API_KEY_SECRET_ARN\":\"${SECRET_A_ARN}\"}"
  if [[ -z "$MCP_ID" ]]; then
    MCP_OUT="$(aws bedrock-agentcore-control create-agent-runtime --region "$AWS_REGION" \
      --agent-runtime-name "$MCP_RUNTIME_NAME" \
      --agent-runtime-artifact "$MCP_ARTIFACT" \
      --role-arn "$MCP_ROLE_ARN" \
      --network-configuration '{"networkMode":"PUBLIC"}' \
      --protocol-configuration '{"serverProtocol":"MCP"}' \
      --lifecycle-configuration '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}' \
      --environment-variables "$MCP_ENV" \
      --tags "Project=$PROJECT_TAG")"
    MCP_ID="$(python3 -c 'import json,sys; print(json.loads(sys.stdin.read())["agentRuntimeId"])' <<<"$MCP_OUT")"
  else
    aws bedrock-agentcore-control update-agent-runtime --region "$AWS_REGION" \
      --agent-runtime-id "$MCP_ID" \
      --agent-runtime-artifact "$MCP_ARTIFACT" \
      --role-arn "$MCP_ROLE_ARN" \
      --network-configuration '{"networkMode":"PUBLIC"}' \
      --protocol-configuration '{"serverProtocol":"MCP"}' \
      --lifecycle-configuration '{"idleRuntimeSessionTimeout":300,"maxLifetime":1800}' \
      --environment-variables "$MCP_ENV" >/dev/null
  fi
  MCP_ARN="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$MCP_ID" --region "$AWS_REGION" --query agentRuntimeArn --output text)"
  state_set mcp_runtime_id "$MCP_ID"
  state_set mcp_runtime_arn "$MCP_ARN"

  wait_runtime_ready "$TRIAGE_ID"
  wait_runtime_ready "$MCP_ID"

  cmd_status
}

cmd_status() {
  if [[ ! -f "$STATE_FILE" ]]; then
    echo "No active learner stack state at $STATE_FILE (LEARNER_ID=${SAFE_ID})"
    return 0
  fi
  cat <<EOF

┌──────────────────────────────────────────────────────────────────────────┐
│  Meridian Learner AWS Stack (LEARNER_ID=${SAFE_ID})                      │
└──────────────────────────────────────────────────────────────────────────┘
  Ops Console (HTTPS) : $(state_get console_url)
  Portal Login Email  : jason.soto@meridianbank.com (Type A) / robert.joyce@meridianbank.com (Type B)
  REST API Base URL   : $(state_get api_base_url)
  Bedrock Model ID    : $(state_get model_id)
  EC2 Instance (SSM)  : $(state_get instance_id)
  CloudFront Dist ID  : $(state_get cloudfront_id)
  Secret ARN (type_a) : $(state_get secret_a_arn)
  Triage Runtime ARN  : $(state_get triage_runtime_arn)
  FastMCP Runtime ARN : $(state_get mcp_runtime_arn)

  Teardown when done  : LEARNER_ID=${SAFE_ID} $HERE/learner_aws_stack.sh down
EOF
}

cmd_verify() {
  init_learner_context
  local api_url console_url mcp_arn triage_arn
  api_url="$(state_get api_base_url)"
  console_url="$(state_get console_url)"
  mcp_arn="$(state_get mcp_runtime_arn)"
  triage_arn="$(state_get triage_runtime_arn)"

  log "Checking Meridian HTTPS health + login gate"
  curl -fsS "${api_url}/health" && echo
  LOGIN_CODE="$(curl -s -o /dev/null -w '%{http_code}' "${console_url}/login")"
  UNAUTH_CODE="$(curl -s -o /dev/null -w '%{http_code}' "${api_url}/disputes/29")"
  echo "  GET /login -> $LOGIN_CODE (expected 200)"
  echo "  GET /api/v1/disputes/29 (no key) -> $UNAUTH_CODE (expected 401)"
  [[ "$LOGIN_CODE" == "200" && "$UNAUTH_CODE" == "401" ]]

  log "Invoking FastMCP AgentCore Runtime ($mcp_arn)"
  (
    cd "$CODEBASE_DIR/labs/integrate/fastmcp_intro"
    AGENT_RUNTIME_ARN="$mcp_arn" AWS_REGION="$AWS_REGION" \
      uv run --offline python runtime_client.py
  )

  log "Invoking Triage Agent AgentCore Runtime ($triage_arn) on dispute 29"
  (
    cd "$CODEBASE_DIR/labs/integrate/fastmcp_intro"
    TRIAGE_ARN="$triage_arn" AWS_REGION="$AWS_REGION" \
      uv run --offline python - <<'PY'
import json, os, uuid
import boto3

client = boto3.client("bedrock-agentcore", region_name=os.environ["AWS_REGION"])
session_id = f"verify-{uuid.uuid4()}"
resp = client.invoke_agent_runtime(
    agentRuntimeArn=os.environ["TRIAGE_ARN"],
    qualifier="DEFAULT",
    runtimeSessionId=session_id,
    contentType="application/json",
    accept="application/json",
    payload=json.dumps({"dispute_id": 29}).encode(),
)
body = resp["response"].read().decode()
resp["response"].close()
print(body)
parsed = json.loads(body)
assert parsed.get("dispute_id") == 29 and parsed.get("ticket_id"), parsed
PY
  )
}

cmd_down() {
  init_learner_context
  log "Tearing down Learner AWS stack (LEARNER_ID=${SAFE_ID})"

  for key in triage_runtime_id mcp_runtime_id; do
    rid="$(state_get "$key")"
    if [[ -n "$rid" ]]; then
      echo "  deleting AgentCore Runtime $rid …"
      aws bedrock-agentcore-control delete-agent-runtime --agent-runtime-id "$rid" --region "$AWS_REGION" >/dev/null 2>&1 || true
    fi
  done

  CF_ID="$(state_get cloudfront_id)"
  if [[ -n "$CF_ID" ]] && aws cloudfront get-distribution --id "$CF_ID" >/dev/null 2>&1; then
    echo "  disabling CloudFront distribution $CF_ID …"
    TMP_CF="$(mktemp -d)"
    python3 - "$CF_ID" "$TMP_CF/disable.json" <<'PY'
import json, subprocess, sys
cf_id, out_path = sys.argv[1:3]
raw = json.loads(subprocess.check_output(["aws", "cloudfront", "get-distribution-config", "--id", cf_id, "--output", "json"]))
etag = raw["ETag"]
cfg = raw["DistributionConfig"]
if cfg.get("Enabled"):
    cfg["Enabled"] = False
    with open(out_path, "w") as f:
        json.dump(cfg, f)
    subprocess.check_call(["aws", "cloudfront", "update-distribution", "--id", cf_id, "--if-match", etag, "--distribution-config", f"file://{out_path}"], stdout=subprocess.DEVNULL)
PY
    rm -rf "$TMP_CF"
  fi

  INSTANCE_ID="$(state_get instance_id)"
  if [[ -n "$INSTANCE_ID" ]]; then
    echo "  terminating EC2 instance $INSTANCE_ID …"
    aws ec2 terminate-instances --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" >/dev/null 2>&1 || true
    aws ec2 wait instance-terminated --region "$AWS_REGION" --instance-ids "$INSTANCE_ID" 2>/dev/null || true
  fi

  SG_ID="$(state_get sg_id)"
  if [[ -n "$SG_ID" ]]; then
    echo "  deleting Security Group $SG_ID …"
    aws ec2 delete-security-group --region "$AWS_REGION" --group-id "$SG_ID" >/dev/null 2>&1 || true
  fi

  for key in triage_runtime_id mcp_runtime_id; do
    rid="$(state_get "$key")"
    if [[ -n "$rid" ]]; then
      for _ in $(seq 1 36); do
        RSTATUS="$(aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id "$rid" --region "$AWS_REGION" --query status --output text 2>/dev/null || echo GONE)"
        [[ "$RSTATUS" == "GONE" || "$RSTATUS" != "DELETING" ]] && break
        sleep 5
      done
    fi
  done

  if [[ -n "$CF_ID" ]] && aws cloudfront get-distribution --id "$CF_ID" >/dev/null 2>&1; then
    echo "  waiting for disabled CloudFront distribution $CF_ID to deploy, then deleting …"
    aws cloudfront wait distribution-deployed --id "$CF_ID"
    ETAG="$(aws cloudfront get-distribution-config --id "$CF_ID" --query ETag --output text)"
    aws cloudfront delete-distribution --id "$CF_ID" --if-match "$ETAG"
  fi

  for sname in "$SECRET_A_NAME" "$SECRET_B_NAME"; do
    aws secretsmanager delete-secret --secret-id "$sname" --region "$AWS_REGION" \
      --force-delete-without-recovery >/dev/null 2>&1 || true
  done

  aws ecr delete-repository --repository-name "$ECR_REPO" --region "$AWS_REGION" --force >/dev/null 2>&1 || true

  if aws s3api head-bucket --bucket "$S3_BUCKET" >/dev/null 2>&1; then
    echo "  emptying and deleting S3 staging bucket $S3_BUCKET …"
    aws s3 rm "s3://${S3_BUCKET}" --recursive --only-show-errors || true
    aws s3api delete-bucket --bucket "$S3_BUCKET" --region "$AWS_REGION" || true
  fi

  for key in triage_runtime_id mcp_runtime_id; do
    rid="$(state_get "$key")"
    if [[ -n "$rid" ]]; then
      aws logs delete-log-group --region "$AWS_REGION" \
        --log-group-name "/aws/bedrock-agentcore/runtimes/${rid}-DEFAULT" >/dev/null 2>&1 || true
    fi
  done

  rm -f "$STATE_FILE"
  echo "Learner stack ($SAFE_ID) torn down cleanly."
}

case "${1:-status}" in
  preflight) cmd_preflight ;;
  up)        cmd_up ;;
  status)    cmd_status ;;
  verify)    cmd_verify ;;
  down)      cmd_down ;;
  *)
    echo "Usage: $0 {preflight|up|status|verify|down}" >&2
    exit 2
    ;;
esac
