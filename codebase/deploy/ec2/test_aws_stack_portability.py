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
