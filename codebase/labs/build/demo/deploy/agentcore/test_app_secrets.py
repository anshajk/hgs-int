"""Tests for AgentCore triage app secret-ARN resolution and $0 mock floor."""

import importlib.util
from pathlib import Path
from unittest.mock import Mock

import boto3
from botocore.stub import Stubber
import pytest

APP_PATH = Path(__file__).with_name("app.py")


def load_app(monkeypatch, env: dict[str, str], boto_factory=None):
    for key in (
        "MERIDIAN_MOCK",
        "MERIDIAN_API_KEY",
        "MERIDIAN_API_KEY_SECRET_ARN",
        "MERIDIAN_BASE_URL",
    ):
        monkeypatch.delenv(key, raising=False)
    for key, val in env.items():
        monkeypatch.setenv(key, val)
    if boto_factory is not None:
        monkeypatch.setattr(boto3, "client", boto_factory)
    spec = importlib.util.spec_from_file_location("triage_agentcore_app", APP_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_resolves_api_key_from_secrets_manager_arn(monkeypatch):
    arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:meridian/aws-stack/key-AbCdEf"
    secrets = boto3.client(
        "secretsmanager",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    factory = Mock(return_value=secrets)
    with Stubber(secrets) as stub:
        stub.add_response(
            "get_secret_value",
            {"SecretString": "mrdn_test_from_secret\n"},
            {"SecretId": arn},
        )
        app_mod = load_app(
            monkeypatch,
            {
                "MERIDIAN_API_KEY_SECRET_ARN": arn,
                "MERIDIAN_BASE_URL": "https://example.cloudfront.net/api/v1",
            },
            boto_factory=factory,
        )
        stub.assert_no_pending_responses()

    factory.assert_called_once_with("secretsmanager", region_name="us-east-1")
    assert app_mod.API_KEY == "mrdn_test_from_secret"


def test_mock_floor_never_calls_aws_and_returns_mock_ticket(monkeypatch):
    factory = Mock(side_effect=AssertionError("Mock floor must not contact AWS"))
    app_mod = load_app(monkeypatch, {"MERIDIAN_MOCK": "1"}, boto_factory=factory)
    out = app_mod.invoke({"dispute_id": 29})
    assert out["dispute_id"] == 29
    assert str(out["ticket_id"]).startswith("MOCK-")
    factory.assert_not_called()


def test_missing_key_and_secret_fails_fast_when_not_mock(monkeypatch):
    with pytest.raises(SystemExit, match="MERIDIAN_API_KEY"):
        load_app(monkeypatch, {})
