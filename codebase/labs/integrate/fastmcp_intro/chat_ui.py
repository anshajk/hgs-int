"""Conversational Gradio UI powered by OpenAI Agents SDK + Meridian FastMCP server.

Run from repo root:
    .venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py           # live Bedrock + live Meridian (:3100)
    .venv/bin/python codebase/labs/integrate/fastmcp_intro/chat_ui.py --mock    # $0 offline MCP floor (no AWS/keys)
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryFile
from typing import TextIO

os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

from agents import Agent, Runner, SQLiteSession
from agents.extensions.models.litellm_model import LitellmModel
from agents.items import ToolCallItem, ToolCallOutputItem
from agents.mcp import MCPServerStdio
import gradio as gr
from mcp.client.stdio import stdio_client

HERE = Path(__file__).resolve().parent
DEMO_DIR = HERE.parents[1] / "build" / "demo"
if str(DEMO_DIR) not in sys.path:
    sys.path.insert(0, str(DEMO_DIR))

from common import MODEL_FAST, configure_litellm, configure_tracing  # type: ignore[import-not-found]  # noqa: E402

SESSIONS: dict[tuple[str, bool], SQLiteSession] = {}


class _LoggedMCPServerStdio(MCPServerStdio):
    """Passes a real file errlog so Windows CREATE_NO_WINDOW never inherits a bad console handle."""

    def __init__(self, *args, errlog: TextIO, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self._errlog = errlog

    def create_streams(self):
        return stdio_client(self.params, errlog=self._errlog)


def mcp_stdio_params(analyst: str, *, live: bool = True) -> dict:
    child_env = {k: v for k, v in os.environ.items() if k != "MERIDIAN_API_KEY"}
    child_env["FASTMCP_LOG_LEVEL"] = "CRITICAL"
    candidates = (
        HERE / ".venv" / "Scripts" / "python.exe",
        HERE / ".venv" / "bin" / "python",
    )
    python_cmd = next((str(p) for p in candidates if p.is_file()), sys.executable)
    args = [str(HERE / "server.py"), "--analyst", analyst] + (["--live"] if live else [])
    return {"command": python_cmd, "args": args, "cwd": str(HERE), "env": child_env}


async def _mock_mcp_turn(message: str, mcp_server: MCPServerStdio, analyst: str) -> list[gr.ChatMessage]:
    """$0 deterministic turn that still speaks real MCP stdio against server.py."""
    cards: list[gr.ChatMessage] = []
    notes: list[str] = []
    ids = re.findall(r"\b\d+\b", message) or ["4417"]
    for did in ids:
        res = await mcp_server.call_tool("lookup_dispute", {"dispute_id": did})
        txt = "\n".join(getattr(c, "text", str(c)) for c in res.content)
        is_err = getattr(res, "is_error", False)
        cards.append(gr.ChatMessage(role="assistant", content=f"```json\n{txt}\n```",
                                    metadata={"title": f"🔧 MCP · lookup_dispute({did})"}))
        notes.append(f"- Dispute `{did}`: **{txt}**" if is_err else f"- Dispute `{did}`: `{txt}`")

    if any(w in message.lower() for w in ("policy", "credit", "reg e")):
        pol = await mcp_server.call_tool("search_policy", {"query": "credit"})
        ptxt = "\n".join(getattr(c, "text", str(c)) for c in pol.content)
        cards.append(gr.ChatMessage(role="assistant", content=ptxt or "(no matches)",
                                    metadata={"title": "🔧 MCP · search_policy('credit')"}))
        notes.append(f"- Policy match: {ptxt}")

    summary = f"**[MOCK · analyst_{analyst}]**\n" + "\n".join(notes)
    return [*cards, gr.ChatMessage(role="assistant", content=summary)]


async def respond(
    message: str,
    history: list,
    analyst: str = "a",
    *,
    live: bool = True,
    mock: bool = False,
) -> list[gr.ChatMessage]:
    analyst = analyst if analyst in ("a", "b") else "a"
    key = (analyst, live)
    if not history or key not in SESSIONS:
        SESSIONS[key] = SQLiteSession(f"meridian-chat-{analyst}")

    with TemporaryFile(mode="w+", encoding="utf-8") as server_errlog:
        try:
            async with _LoggedMCPServerStdio(
                name=f"meridian-analyst-{analyst}",
                params=mcp_stdio_params(analyst, live=live and not mock),
                errlog=server_errlog,
                cache_tools_list=True,
                client_session_timeout_seconds=20,
            ) as mcp_server:
                if mock:
                    return await _mock_mcp_turn(message, mcp_server, analyst)

                configure_litellm()
                agent = Agent(
                    name=f"Meridian Analyst {analyst.upper()} Assistant",
                    instructions=(
                        f"You assist Meridian Bank dispute analyst_{analyst} (scope: type_{analyst}). "
                        "Always use the Meridian MCP tools to answer questions about queues, disputes, "
                        "evidence, Customer 360 profiles, account transactions, Regulation E policies, "
                        "or ticket creation. Cite exact IDs and [chunk N] policy sections; if a tool "
                        "returns Access denied, report clearly that the dispute is outside your RBAC scope."
                    ),
                    model=LitellmModel(model=MODEL_FAST),
                    mcp_servers=[mcp_server],
                )
                try:
                    result = await Runner.run(agent, message, session=SESSIONS[key])
                except Exception as exc:
                    msg = str(exc)
                    if any(tok in msg for tok in ("SSO", "TokenRetrievalError", "ExpiredToken", "NoCredentialsError")):
                        profile = os.environ.get("AWS_PROFILE", "meridian-dev")
                        return [gr.ChatMessage(
                            role="assistant",
                            content=(
                                f"⚠️ **AWS Bedrock credentials expired or missing.**\n\n"
                                f"Run `aws sso login --profile {profile}` in your terminal and resend "
                                f"(no UI restart needed), or run with `--mock` for `$0` offline mode.\n\n"
                                f"`{type(exc).__name__}: {msg}`"
                            ),
                        )]
                    raise
        finally:
            try:
                server_errlog.seek(0)
                captured = server_errlog.read()
                if captured and sys.stderr is not None:
                    sys.stderr.write(captured)
                    sys.stderr.flush()
            except OSError:
                pass

    cards: list[gr.ChatMessage] = []
    outputs = [str(it.output) for it in result.new_items if isinstance(it, ToolCallOutputItem)]
    calls = [it.raw_item for it in result.new_items if isinstance(it, ToolCallItem)]
    for idx, call in enumerate(calls):
        tname = getattr(call, "name", "mcp_tool")
        targs = getattr(call, "arguments", "{}")
        tout = outputs[idx] if idx < len(outputs) else ""
        cards.append(gr.ChatMessage(
            role="assistant",
            content=f"**Args:** `{targs}`\n\n```json\n{tout[:1500]}\n```",
            metadata={"title": f"🔧 MCP · {tname}"},
        ))
    return [*cards, gr.ChatMessage(role="assistant", content=str(result.final_output))]


def build_ui(*, live: bool = True, mock: bool = False) -> gr.Blocks:
    mode_tag = "MOCK ($0 offline fixtures)" if mock else f"LIVE ({MODEL_FAST.split('/')[-1]} + Meridian /api/v1)"

    async def _chat_fn(message: str, history: list, analyst: str):
        return await respond(message, history, analyst, live=live, mock=mock)

    return gr.ChatInterface(
        fn=_chat_fn,
        title="Meridian Dispute Copilot — OpenAI Agents SDK + FastMCP",
        description=f"**Mode:** `{mode_tag}` · Connected to `fastmcp_intro/server.py` over MCP stdio (expand any `🔧 MCP · <tool>` card to inspect tool calls).",
        additional_inputs=[
            gr.Radio(
                choices=[("Default Key Profile (A)", "a"), ("Secondary Key Profile (B)", "b")],
                value="a",
                label="Server API Key Profile",
            )
        ],
        additional_inputs_accordion=gr.Accordion(label="Advanced: Server Key Profile", open=False),
        examples=[
            ["List the top 5 Reg-E breached disputes in the queue.", "a"],
            ["Investigate dispute 29: pull dispute details, evidence, and Customer 360 profile.", "a"],
            ["List recent transactions on account 7419 and search Regulation E provisional credit policy.", "a"],
            ["Create an investigation ticket on dispute 29 with idempotency key chat-demo-29-v1.", "a"],
        ] if not mock else [
            ["Check dispute 4417 and provisional credit policy", "a"],
            ["Search policy for credit", "a"],
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mock", action="store_true", help="$0 offline MCP mode (no AWS or API keys)")
    parser.add_argument("--offline-fixtures", action="store_true", help="Use Bedrock LLM with offline server.py fixtures")
    parser.add_argument("--port", type=int, default=7860, help="Local port for Gradio UI (default: 7860)")
    args = parser.parse_args()
    if not args.mock:
        configure_tracing("meridian-mcp-chat")
    build_ui(live=not args.offline_fixtures, mock=args.mock).launch(
        server_name="127.0.0.1",
        server_port=args.port,
        show_error=True,
    )
