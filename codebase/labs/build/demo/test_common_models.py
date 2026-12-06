"""Tests for learner default models vs local env overrides + Ergo tool support."""

import importlib.util
from pathlib import Path

COMMON_PATH = Path(__file__).with_name("common.py")


def load_common(monkeypatch, env: dict[str, str]):
    for k in ("MODEL_FAST", "MODEL_SMART", "MERIDIAN_BASE_URL", "MERIDIAN_API_KEY"):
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
    mod = load_common(monkeypatch, {})
    assert mod.MODEL_FAST == "bedrock/converse/us.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert mod.MODEL_SMART == "bedrock/converse/us.anthropic.claude-sonnet-4-5-20250929-v1:0"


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
