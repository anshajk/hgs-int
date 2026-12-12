"""Portability tests for aws_stack.sh and checked-in IAM bootstrap templates."""

import json
import re
import subprocess
from pathlib import Path

EC2_DIR = Path(__file__).parent
IAM_DIR = EC2_DIR / "iam"
STACK_SH = EC2_DIR / "aws_stack.sh"

EXPECTED_TEMPLATES = (
    "ec2-trust-policy.json",
    "ec2-execution-policy.json",
    "agentcore-trust-policy.json",
    "triage-execution-policy.json",
    "mcp-execution-policy.json",
    "deployer-policy.json",
    "learner-sandbox-policy.json",
)


def test_all_iam_templates_exist_and_render_valid_account_agnostic_json():
    for name in EXPECTED_TEMPLATES:
        path = IAM_DIR / name
        assert path.is_file(), f"Missing IAM template: {path}"
        raw = path.read_text()
        assert not re.search(r"\b\d{12}\b", raw), f"Hardcoded 12-digit account ID in {name}"
        rendered = (
            raw.replace("__ACCOUNT_ID__", "123456789012")
            .replace("__REGION__", "us-west-2")
        )
        doc = json.loads(rendered)
        assert doc["Version"] == "2012-10-17"
        assert isinstance(doc["Statement"], list) and doc["Statement"]


def test_templates_cover_custom_models_and_workload_identity_teardown():
    triage_doc = json.loads(
        (IAM_DIR / "triage-execution-policy.json")
        .read_text()
        .replace("__ACCOUNT_ID__", "123456789012")
        .replace("__REGION__", "us-east-1")
    )
    bedrock_stmts = [
        s for s in triage_doc["Statement"]
        if "bedrock:InvokeModelWithResponseStream" in (
            s["Action"] if isinstance(s["Action"], list) else [s["Action"]]
        )
    ]
    assert bedrock_stmts, "Missing Bedrock streaming statement in triage-execution-policy.json"
    resources = bedrock_stmts[0]["Resource"]
    assert any("inference-profile/*" in r for r in resources)
    assert any("foundation-model/*" in r for r in resources)

    deployer_raw = (IAM_DIR / "deployer-policy.json").read_text()
    assert "workload-identity-directory/default" in deployer_raw


def test_aws_stack_script_supports_bootstrap_iam_and_portable_vpc_s3():
    subprocess.run(["bash", "-n", str(STACK_SH)], check=True)
    script = STACK_SH.read_text()

    assert "bootstrap-iam)" in script
    assert "LocationConstraint" in script
    assert "MERIDIAN_VPC_ID" in script
    assert "MERIDIAN_SUBNET_ID" in script
    assert "Values=${AWS_REGION}a" not in script

    proc = subprocess.run(
        ["bash", str(STACK_SH), "help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "bootstrap-iam" in proc.stderr


def test_learner_sandbox_policy_and_learner_script_exist_and_need_no_iam_admin():
    policy_path = IAM_DIR / "learner-sandbox-policy.json"
    assert policy_path.is_file()
    doc = json.loads(
        policy_path.read_text()
        .replace("__ACCOUNT_ID__", "123456789012")
        .replace("__REGION__", "us-east-1")
    )
    actions = {
        act
        for stmt in doc["Statement"]
        if stmt["Effect"] == "Allow"
        for act in (stmt["Action"] if isinstance(stmt["Action"], list) else [stmt["Action"]])
    }
    # Wide sandbox service permissions to prevent classroom hiccups
    for required in (
        "bedrock:*",
        "bedrock-agentcore:*",
        "ec2:*",
        "cloudfront:*",
        "ecr:*",
        "ssm:*",
        "iam:PassRole",
        "aws-marketplace:Subscribe",
    ):
        assert required in actions, f"Missing {required} in learner-sandbox-policy.json"
    # Learners do NOT get IAM admin / role-creation actions
    for forbidden in ("iam:*", "iam:CreateRole", "iam:CreateUser", "sso-admin:*"):
        assert forbidden not in actions

    learner_sh = EC2_DIR / "learner_aws_stack.sh"
    assert learner_sh.is_file()
    subprocess.run(["bash", "-n", str(learner_sh)], check=True)
    ltxt = learner_sh.read_text()
    assert "LEARNER_ID" in ltxt
    assert "aws.env" in ltxt
    assert "create-role" not in ltxt

    proc = subprocess.run(
        ["bash", str(learner_sh), "help"],
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 2
    assert "preflight" in proc.stderr and "up" in proc.stderr


def test_sandbox_scripts_load_aws_env_crlf_and_auto_bootstrap_when_permitted():
    stack_txt = STACK_SH.read_text()
    learner_txt = (EC2_DIR / "learner_aws_stack.sh").read_text()

    # Both scripts must auto-load codebase/aws.env and strip Windows CR (\r)
    assert 'aws.env"' in stack_txt
    assert "\\r" in stack_txt or "${v%$'\\r'}" in stack_txt
    assert "\\r" in learner_txt or "${v%$'\\r'}" in learner_txt

    # When roles are missing in a fresh per-learner sandbox, preflight attempts
    # aws_stack.sh bootstrap-iam automatically before failing closed.
    assert 'aws_stack.sh" bootstrap-iam' in learner_txt

