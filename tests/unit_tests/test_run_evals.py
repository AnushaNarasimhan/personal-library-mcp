"""Tests for `evals.run_evals._resolve_credentials`.

Covers only the pure credential-selection logic — the rest of `run_evals.main`
makes a real network call and is exercised manually, not under pytest.
"""

from evals.run_evals import _resolve_credentials


def test_resolve_credentials_prefers_litellm_over_anthropic(monkeypatch):
    """A LiteLLM gateway pair should win over a plain Anthropic key, since a
    LiteLLM-issued key 401s against the real Anthropic API directly."""
    monkeypatch.setenv("LITELLM_API_KEY", "litellm-key")
    monkeypatch.setenv("LITELLM_BASE_URL", "https://litellm.example.com")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")

    api_key, base_url = _resolve_credentials()

    assert api_key == "litellm-key"
    assert base_url == "https://litellm.example.com"


def test_resolve_credentials_falls_back_to_anthropic_when_no_litellm(monkeypatch):
    monkeypatch.delenv("LITELLM_API_KEY", raising=False)
    monkeypatch.delenv("LITELLM_BASE_URL", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-key")
    monkeypatch.delenv("ANTHROPIC_BASE_URL", raising=False)

    api_key, base_url = _resolve_credentials()

    assert api_key == "anthropic-key"
    assert base_url is None


def test_resolve_credentials_returns_none_when_nothing_is_set(monkeypatch):
    for var in ("LITELLM_API_KEY", "LITELLM_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(var, raising=False)

    api_key, base_url = _resolve_credentials()

    assert api_key is None
    assert base_url is None


def test_resolve_credentials_uses_litellm_key_with_anthropic_base_url_independently(monkeypatch):
    """The key and base-url choices are independent: a LiteLLM key with no
    LiteLLM base URL set should still fall back to ANTHROPIC_BASE_URL, not
    force the two to be resolved as an all-or-nothing pair."""
    monkeypatch.setenv("LITELLM_API_KEY", "litellm-key")
    monkeypatch.delenv("LITELLM_BASE_URL", raising=False)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://api.anthropic.com")

    api_key, base_url = _resolve_credentials()

    assert api_key == "litellm-key"
    assert base_url == "https://api.anthropic.com"
