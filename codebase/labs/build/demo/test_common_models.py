"""Tests for learner default models vs local env overrides + Ergo tool support."""

import importlib.util
from pathlib import Path

import pytest

COMMON_PATH = Path(__file__).with_name("common.py")


def load_common(monkeypatch, env: dict[str, str]):
    for k in ("MODEL_FAST", "MODEL_SMART", "MERIDIAN_BASE_URL", "MERIDIAN_API_KEY", "PHOENIX_UI_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    spec = importlib.util.spec_from_file_location("build_demo_common_test", COMMON_PATH)
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    # Prevent reading developer's local gitignored .env during clean-clone test
    orig_exists = Path.exists
    monkeypatch.setattr(
        Path,
        "exists",
        lambda self: False if self == COMMON_PATH.with_name(".env") else orig_exists(self),
    )
    spec.loader.exec_module(mod)
    return mod


def test_clean_clone_defaults_to_claude_haiku_and_sonnet(monkeypatch):
    import litellm

    mod = load_common(monkeypatch, {})
    assert mod.MODEL_FAST == "bedrock/converse/us.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert mod.MODEL_SMART == "bedrock/converse/us.anthropic.claude-sonnet-4-6"
    mod.configure_litellm()
    assert litellm.supports_function_calling(model=mod.MODEL_SMART) is True


def test_configure_litellm_enables_tool_calling_for_ergo_override(monkeypatch):
    import litellm

    mod = load_common(
        monkeypatch,
        {
            "MODEL_FAST": "bedrock/converse/us.amazon.nova-2-lite-v1:0",
            "MODEL_SMART": "bedrock/converse/us.amazon.ergo-1.0",
        },
    )
    mod.configure_litellm()
    assert litellm.modify_params is True
    assert litellm.supports_function_calling(model="bedrock/converse/us.amazon.ergo-1.0") is True


def test_configure_tracing_falls_back_cleanly_when_phoenix_unreachable(monkeypatch):
    from agents.tracing import get_trace_provider

    mod = load_common(monkeypatch, {"PHOENIX_UI_URL": "http://127.0.0.1:1"})
    provider = mod.configure_tracing("meridian-test")
    assert provider is None
    assert get_trace_provider()._disabled is True


def test_configure_tracing_falls_back_when_phoenix_not_installed(monkeypatch):
    import sys
    from agents.tracing import get_trace_provider

    monkeypatch.setitem(sys.modules, "phoenix", None)
    monkeypatch.setitem(sys.modules, "phoenix.otel", None)
    mod = load_common(monkeypatch, {"PHOENIX_UI_URL": "http://127.0.0.1:6006"})
    assert mod.configure_tracing("meridian-test") is None
    assert get_trace_provider()._disabled is True


def test_configure_tracing_instruments_openai_agents_when_phoenix_reachable(monkeypatch):
    pytest.importorskip("phoenix.otel")
    oi_mod = pytest.importorskip("openinference.instrumentation.openai_agents")
    OpenAIAgentsInstrumentor = oi_mod.OpenAIAgentsInstrumentor

    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")

        def do_POST(self):
            n = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(n)
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        ui_url = f"http://127.0.0.1:{server.server_port}"
        mod = load_common(monkeypatch, {"PHOENIX_UI_URL": ui_url})
        provider = mod.configure_tracing("meridian-test")
        assert provider is not None
        assert OpenAIAgentsInstrumentor().is_instrumented_by_opentelemetry is True
    finally:
        OpenAIAgentsInstrumentor().uninstrument()
        server.shutdown()
        server.server_close()
