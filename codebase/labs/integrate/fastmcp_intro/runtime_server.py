"""AgentCore adapter: same tools, Streamable HTTP, optional Secrets Manager key."""

import os
from urllib.parse import urlsplit

import boto3
from botocore.utils import ArnParser
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

from server import create_server


def create_runtime_server() -> FastMCP:
    analyst = os.environ.get("MERIDIAN_ANALYST", "a")
    secret_arn = os.environ.get("MERIDIAN_API_KEY_SECRET_ARN")
    base_url = os.environ.get("MERIDIAN_BASE_URL", "")
    api_key = None
    if secret_arn:
        destination = urlsplit(base_url)
        if (
            destination.scheme != "https" or not destination.hostname
            or destination.username or destination.password
            or destination.query or destination.fragment
        ):
            raise ValueError("Cloud writes require MERIDIAN_BASE_URL with a clean HTTPS URL")
        region = ArnParser().parse_arn(secret_arn)["region"]
        secrets = boto3.client("secretsmanager", region_name=region)
        secret = secrets.get_secret_value(SecretId=secret_arn)
        api_key = secret.get("SecretString", "").strip()
        if not api_key:
            raise ValueError("The Meridian secret must contain a non-empty plaintext API key")

    mcp = create_server(
        analyst, api_key=api_key, base_url=base_url,
        allow_remote_https=bool(secret_arn),
    )

    @mcp.custom_route("/ping", methods=["GET"])
    async def ping(request: Request) -> JSONResponse:
        return JSONResponse({"status": "Healthy"})

    return mcp


if __name__ == "__main__":
    create_runtime_server().run(
        transport="http", host="0.0.0.0", port=8000, path="/mcp",
        stateless_http=True, json_response=True, show_banner=False,
    )
