"""Tests for the Gradio + OpenAI Agents SDK + FastMCP chatbot (chat_ui.py)."""

import asyncio
from pathlib import Path
import sys

import pytest

gr = pytest.importorskip("gradio")
pytest.importorskip("agents")

sys.path.insert(0, str(Path(__file__).resolve().parent))


def test_mock_turn_uses_real_mcp_stdio_and_enforces_rbac():
    import chat_ui

    # Analyst A can read Type-A fixture dispute 4417 and policy over real MCP stdio
    msgs_a = asyncio.run(
        chat_ui.respond("Check dispute 4417 and provisional credit policy", [], "a", live=False, mock=True)
    )
    assert len(msgs_a) >= 2
    titles_a = [m.metadata.get("title", "") for m in msgs_a if m.metadata]
    assert any("lookup_dispute" in t for t in titles_a)
    assert "NORTHGATE DIGITAL" in msgs_a[-1].content

    # Analyst B is denied on Type-A dispute 4417 over the exact same MCP server
    msgs_b = asyncio.run(
        chat_ui.respond("Check dispute 4417", [], "b", live=False, mock=True)
    )
    assert any("Access denied" in str(m.content) for m in msgs_b)


def test_build_mcp_params_and_gradio_interface():
    import chat_ui

    params = chat_ui.mcp_stdio_params("a", live=True)
    assert params["args"][-3:] == ["--analyst", "a", "--live"]

    app = chat_ui.build_ui(live=False, mock=True)
    assert isinstance(app, gr.Blocks)


def test_chat_ui_uses_file_errlog_and_survives_broken_parent_stderr(monkeypatch):
    import errno
    import chat_ui

    class BrokenStderr:
        def write(self, _s: str) -> int:
            raise OSError(errno.EBADF, "Bad file descriptor")

        def flush(self) -> None:
            raise OSError(errno.EBADF, "Bad file descriptor")

    monkeypatch.setattr(sys, "stderr", BrokenStderr())
    msgs = asyncio.run(chat_ui.respond("Check dispute 4417", [], "a", live=False, mock=True))
    assert "NORTHGATE DIGITAL" in msgs[-1].content

