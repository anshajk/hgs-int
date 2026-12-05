"""Runtime contract tests: no AWS account, credentials, or Meridian writes."""

import json
from io import BytesIO
from unittest.mock import Mock

import pytest
from starlette.testclient import TestClient

from meridian_api import MeridianAPI


@pytest.fixture(autouse=True)
def runtime_environment(monkeypatch):
    for name in (
        "MERIDIAN_ANALYST", "MERIDIAN_API_KEY_SECRET_ARN", "MERIDIAN_BASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def test_runtime_serves_health_and_stateless_mcp_without_aws(monkeypatch):
    import runtime_server
    from runtime_client import call_mcp

    aws = Mock(side_effect=AssertionError("Default startup must not contact AWS"))
    monkeypatch.setattr(runtime_server.boto3, "client", aws)
    app = runtime_server.create_runtime_server().http_app(
        path="/mcp", stateless_http=True, json_response=True,
    )
    with TestClient(app) as http:
        assert http.get("/ping").json() == {"status": "Healthy"}

        def invoke_locally(**request):
            response = http.post("/mcp", headers={
                "Accept": request["accept"],
                "MCP-Protocol-Version": request["mcpProtocolVersion"],
                "Mcp-Method": request["mcpMethod"],
                **({"Mcp-Name": request["mcpName"]} if "mcpName" in request else {}),
                "X-Amzn-Bedrock-AgentCore-Runtime-Session-Id": request["runtimeSessionId"],
            }, json=json.loads(request["payload"]))
            assert response.status_code == 200, response.text
            return {"response": BytesIO(response.content)}

        client = Mock()
        client.invoke_agent_runtime.side_effect = invoke_locally
        result = call_mcp(client, "test-arn", "test-session", "tools/list")
        assert {tool["name"] for tool in result["tools"]} == {
            "lookup_dispute", "search_policy",
        }
        with pytest.raises(RuntimeError, match="Access denied"):
            call_mcp(client, "test-arn", "test-session", "tools/call", {
                "name": "lookup_dispute", "arguments": {"dispute_id": "8120"},
            })
    aws.assert_not_called()


def test_remote_https_requires_explicit_opt_in():
    with pytest.raises(ValueError, match="localhost"):
        MeridianAPI("a", "test-key", "https://meridian.example/api/v1")
    api = MeridianAPI(
        "a", "test-key", "https://meridian.example/api/v1",
        allow_remote_https=True,
    )
    assert api.base_url == "https://meridian.example/api/v1"
    assert not api.simulate_unavailable and not api.simulate_lost_response


@pytest.mark.parametrize("url", [
    "http://meridian.example/api/v1",
    "https://user:password@meridian.example/api/v1",
    "https://meridian.example/api/v1?key=value",
    "https://meridian.example/api/v1#fragment",
])
def test_remote_opt_in_still_rejects_unsafe_urls(url):
    with pytest.raises(ValueError):
        MeridianAPI("a", "test-key", url, allow_remote_https=True)


def test_runtime_enables_writes_from_the_secrets_region(monkeypatch):
    import boto3
    from botocore.stub import Stubber
    import runtime_server
    from fastmcp import Client
    import asyncio

    arn = "arn:aws:secretsmanager:us-east-1:123456789012:secret:meridian-test-abcdef"
    monkeypatch.setenv("MERIDIAN_API_KEY_SECRET_ARN", arn)
    monkeypatch.setenv("MERIDIAN_BASE_URL", "https://meridian.example/api/v1")
    secrets = boto3.client(
        "secretsmanager", region_name="us-east-1",
        aws_access_key_id="testing", aws_secret_access_key="testing",
    )
    factory = Mock(return_value=secrets)
    monkeypatch.setattr(runtime_server.boto3, "client", factory)
    with Stubber(secrets) as stub:
        stub.add_response(
            "get_secret_value", {"SecretString": "test-key"}, {"SecretId": arn},
        )
        server = runtime_server.create_runtime_server()
        stub.assert_no_pending_responses()
    factory.assert_called_once_with("secretsmanager", region_name="us-east-1")

    async def tools():
        async with Client(server) as client:
            return {tool.name for tool in await client.list_tools()}

    assert "create_ticket" in asyncio.run(tools())


def test_runtime_requires_https_before_loading_secret(monkeypatch):
    import runtime_server

    monkeypatch.setenv("MERIDIAN_API_KEY_SECRET_ARN", "test-secret")
    monkeypatch.setenv("MERIDIAN_BASE_URL", "http://localhost:3100/api/v1")
    aws = Mock(side_effect=AssertionError("Do not load secret for invalid config"))
    monkeypatch.setattr(runtime_server.boto3, "client", aws)
    with pytest.raises(ValueError, match="HTTPS"):
        runtime_server.create_runtime_server()
    aws.assert_not_called()


def test_runtime_client_uses_iam_mcp_requests_and_surfaces_errors():
    from runtime_client import call_mcp

    class Body:
        closed = False

        def read(self):
            return json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": []}}).encode()

        def close(self):
            self.closed = True

    body = Body()
    client = Mock()
    client.invoke_agent_runtime.return_value = {"response": body}
    assert call_mcp(client, "test-arn", "test-session", "tools/list") == {"tools": []}
    request = client.invoke_agent_runtime.call_args.kwargs
    assert request["mcpProtocolVersion"] == "2026-07-28"
    assert request["runtimeSessionId"] == "test-session"
    assert json.loads(request["payload"])["method"] == "tools/list"
    assert body.closed

    body.read = lambda: b'{"jsonrpc":"2.0","id":1,"error":{"message":"Denied"}}'
    with pytest.raises(RuntimeError, match="Denied"):
        call_mcp(client, "test-arn", "test-session", "tools/list")
