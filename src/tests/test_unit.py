"""
Unit tests for the healing engine internals.
No Playwright / Ollama required — uses mocks.
"""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from pytest_self_healer.healing_engine import (
    _compress_dom,
    _extract_json,
    _build_prompt,
    HealingEngine,
    HealingReport,
    OllamaProvider,
    AnthropicProvider,
    create_provider,
)


# ─────────────────────────────────────────────────────────────────────────────
# DOM compression
# ─────────────────────────────────────────────────────────────────────────────

def test_compress_dom_removes_scripts():
    html = "<html><head><script>evil()</script></head><body><button id='btn'>Click</button></body></html>"
    result = _compress_dom(html)
    assert "evil" not in result
    assert "btn" in result


def test_compress_dom_truncates():
    big_html = "<div>" + ("x" * 10000) + "</div>"
    result = _compress_dom(big_html, max_chars=500)
    assert len(result) <= 550  # small tolerance for truncation note
    assert "truncated" in result


def test_compress_dom_keeps_semantic_attrs():
    html = """<input id="email" data-testid="email-input" aria-label="Email"
                     class="form-control" style="color:red" onclick="bad()">"""
    result = _compress_dom(html)
    assert 'id="email"' in result
    assert 'data-testid="email-input"' in result
    assert 'aria-label="Email"' in result
    assert "onclick" not in result
    assert "style" not in result


# ─────────────────────────────────────────────────────────────────────────────
# JSON extraction
# ─────────────────────────────────────────────────────────────────────────────

def test_extract_json_clean():
    raw = '{"selector": "#login-btn", "confidence": "high", "reasoning": "has id"}'
    result = _extract_json(raw)
    assert result["selector"] == "#login-btn"
    assert result["confidence"] == "high"


def test_extract_json_with_preamble():
    raw = "Sure! Here is the answer:\n{\"selector\": \"button[type='submit']\", \"confidence\": \"medium\", \"reasoning\": \"submit button\"}"
    result = _extract_json(raw)
    assert result["selector"] == "button[type='submit']"


def test_extract_json_invalid_returns_none():
    raw = "I cannot find an appropriate selector for this element."
    result = _extract_json(raw)
    assert result is None


# ─────────────────────────────────────────────────────────────────────────────
# Prompt construction
# ─────────────────────────────────────────────────────────────────────────────

def test_build_prompt_contains_key_parts():
    prompt = _build_prompt(
        element_purpose="submit button",
        original_selector="#old-btn",
        dom_snapshot="<button id='new-btn'>Submit</button>",
    )
    assert "#old-btn" in prompt
    assert "submit button" in prompt
    assert "<button id='new-btn'>" in prompt
    assert "data-testid" in prompt  # preference instructions


# ─────────────────────────────────────────────────────────────────────────────
# HealingReport
# ─────────────────────────────────────────────────────────────────────────────

def test_healing_report_tracking():
    from pytest_self_healer.healing_engine import HealingAttempt
    report = HealingReport()
    report.record(HealingAttempt(
        original_selector="#a", element_purpose="btn",
        suggested_selector="#b", success=True
    ))
    report.record(HealingAttempt(
        original_selector="#c", element_purpose="link",
        suggested_selector="NONE", success=False
    ))
    assert report.total_healings_attempted == 2
    assert report.successful_healings == 1
    assert report.failed_healings == 1
    data = json.loads(report.to_json())
    assert len(data["attempts"]) == 2


def test_healing_attempt_has_provider_field():
    from pytest_self_healer.healing_engine import HealingAttempt
    attempt = HealingAttempt(
        original_selector="#a",
        element_purpose="btn",
        suggested_selector="#b",
        success=True,
        provider="anthropic",
    )
    report = HealingReport()
    report.record(attempt)
    result = json.loads(report.to_json())
    assert result["attempts"][0]["provider"] == "anthropic"


# ─────────────────────────────────────────────────────────────────────────────
# OllamaProvider availability check
# ─────────────────────────────────────────────────────────────────────────────

def test_ollama_provider_unavailable():
    provider = OllamaProvider(base_url="http://localhost:99999")
    assert provider.is_available() is False


# ─────────────────────────────────────────────────────────────────────────────
# HealingEngine (mocked)
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_healing_engine_uses_cache():
    """After first healing, second call for same selector skips LLM."""
    mock_page = MagicMock()
    mock_page.content = AsyncMock(return_value="<button id='new'>Submit</button>")

    good_locator = MagicMock()
    good_locator.wait_for = AsyncMock()

    def locator_side_effect(sel):
        if sel == "#old":
            bad = MagicMock()
            bad.wait_for = AsyncMock(side_effect=Exception("not found"))
            return bad
        return good_locator

    mock_page.locator = MagicMock(side_effect=locator_side_effect)

    report = HealingReport()
    engine = HealingEngine(page=mock_page, llm=OllamaProvider(), report=report)

    engine._cache["#old"] = "#new"

    result = await engine.find("#old", "submit button")
    mock_page.locator.assert_called_with("#new")


@pytest.mark.asyncio
async def test_healing_engine_no_healing_needed():
    """When selector works fine, LLM is never called."""
    mock_page = MagicMock()
    locator = MagicMock()
    locator.wait_for = AsyncMock()
    mock_page.locator = MagicMock(return_value=locator)

    report = HealingReport()
    engine = HealingEngine(page=mock_page, llm=OllamaProvider(), report=report)

    with patch.object(engine.llm, "ask") as mock_ask:
        await engine.find("#valid-selector", "a working button")
        mock_ask.assert_not_called()

    assert report.total_healings_attempted == 0


# ─────────────────────────────────────────────────────────────────────────────
# AnthropicProvider
# ─────────────────────────────────────────────────────────────────────────────

def test_anthropic_provider_available_when_key_set():
    provider = AnthropicProvider(api_key="sk-ant-fake-key")
    assert provider.is_available() is True


def test_anthropic_provider_unavailable_when_no_key():
    provider = AnthropicProvider(api_key="")
    assert provider.is_available() is False


def test_anthropic_provider_name():
    provider = AnthropicProvider(api_key="sk-ant-fake-key")
    assert provider.name == "anthropic"


def test_anthropic_provider_ask_returns_text_and_elapsed(monkeypatch):
    import anthropic as anthropic_sdk

    fake_text = '{"selector": "#login-btn", "confidence": "high", "reasoning": "has id"}'
    fake_content = MagicMock()
    fake_content.text = fake_text

    fake_response = MagicMock()
    fake_response.content = [fake_content]

    fake_messages = MagicMock()
    fake_messages.create = MagicMock(return_value=fake_response)

    fake_client = MagicMock()
    fake_client.messages = fake_messages

    monkeypatch.setattr(anthropic_sdk, "Anthropic", lambda **kwargs: fake_client)

    provider = AnthropicProvider(api_key="sk-ant-fake-key", model="claude-haiku-4-5-20251001")
    text, elapsed_ms = provider.ask("test prompt")

    assert text == fake_text
    assert elapsed_ms >= 0
    fake_messages.create.assert_called_once_with(
        model="claude-haiku-4-5-20251001",
        max_tokens=256,
        messages=[{"role": "user", "content": "test prompt"}],
    )


# ─────────────────────────────────────────────────────────────────────────────
# create_provider factory
# ─────────────────────────────────────────────────────────────────────────────

def test_create_provider_ollama_explicit():
    provider = create_provider(provider="ollama")
    assert isinstance(provider, OllamaProvider)
    assert provider.name == "ollama"


def test_create_provider_anthropic_explicit():
    provider = create_provider(provider="anthropic", anthropic_api_key="sk-ant-fake")
    assert isinstance(provider, AnthropicProvider)
    assert provider.name == "anthropic"


def test_create_provider_anthropic_requires_key():
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        create_provider(provider="anthropic", anthropic_api_key=None)


def test_create_provider_auto_uses_anthropic_when_key_in_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    provider = create_provider(provider="auto")
    assert isinstance(provider, AnthropicProvider)
    assert provider.api_key == "sk-ant-from-env"


def test_create_provider_auto_uses_ollama_when_no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    provider = create_provider(provider="auto")
    assert isinstance(provider, OllamaProvider)


def test_create_provider_flag_key_takes_precedence_over_env(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env")
    provider = create_provider(provider="anthropic", anthropic_api_key="sk-ant-from-flag")
    assert isinstance(provider, AnthropicProvider)
    assert provider.api_key == "sk-ant-from-flag"


def test_create_provider_default_is_ollama(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    provider = create_provider(provider="ollama")
    assert isinstance(provider, OllamaProvider)
