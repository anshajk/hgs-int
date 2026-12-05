"""Read-only AgentCore smoke test. Boto3 signs the MCP requests with IAM/SigV4."""

import json
import os
import uuid

import boto3


def call_mcp(
    client, runtime_arn: str, session_id: str, method: str, params: dict | None = None,
) -> dict:
    # MCP 2026-07-28 carries negotiation on each request, not in an initialize call.
    message = {"jsonrpc": "2.0", "id": 1, "method": method, "params": {
        **(params or {}),
        "_meta": {
            "io.modelcontextprotocol/protocolVersion": "2026-07-28",
            "io.modelcontextprotocol/clientCapabilities": {},
        },
    }}
    tool_header = {"mcpName": params["name"]} if method == "tools/call" and params else {}
    response = client.invoke_agent_runtime(
        agentRuntimeArn=runtime_arn, qualifier="DEFAULT",
        runtimeSessionId=session_id, mcpProtocolVersion="2026-07-28",
        mcpMethod=method, contentType="application/json",
        accept="application/json, text/event-stream",
        payload=json.dumps(message).encode(),
        **tool_header,
    )
    stream = response["response"]
    try:
        reply = json.loads(stream.read())
    finally:
        stream.close()
    if "error" in reply:
        raise RuntimeError(f"MCP request failed: {reply['error']}")
    result = reply["result"]
    if result.get("isError"):
        raise RuntimeError(f"MCP tool failed: {result['content']}")
    return result


if __name__ == "__main__":
    runtime_arn = os.environ["AGENT_RUNTIME_ARN"]
    client = boto3.client("bedrock-agentcore", region_name=os.environ["AWS_REGION"])
    session_id = str(uuid.uuid4())
    tools = call_mcp(client, runtime_arn, session_id, "tools/list")
    print("Tools:", ", ".join(tool["name"] for tool in tools["tools"]))
    policy = call_mcp(client, runtime_arn, session_id, "tools/call", {
        "name": "search_policy", "arguments": {"query": "credit"},
    })
    print(json.dumps(policy, indent=2))
