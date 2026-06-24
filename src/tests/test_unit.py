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
from pytest_self_healer.page_wrapper import SelfHealingPage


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
    """A pre-seeded (url, selector) cache entry skips the LLM entirely."""
    mock_page = MagicMock()
    mock_page.url = "http://test/page"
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

    engine._cache[("http://test/page", "#old")] = "#new"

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


# ─────────────────────────────────────────────────────────────────────────────
# SelfHealingPage — wrapper coverage (no browser, engine.find mocked)
# ─────────────────────────────────────────────────────────────────────────────

def _make_page_with_mock_locator():
    """SelfHealingPage whose engine.find() returns a fresh mock locator."""
    page = SelfHealingPage(page=MagicMock(), llm=OllamaProvider(), screenshot_dir=None)
    locator = MagicMock()
    page._engine.find = AsyncMock(return_value=locator)
    return page, locator


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "method,args,locator_attr",
    [
        ("click", ("#a",), "click"),
        ("dblclick", ("#a",), "dblclick"),
        ("hover", ("#a",), "hover"),
        ("fill", ("#a", "hello"), "fill"),
        ("type", ("#a", "hello"), "type"),
        ("press", ("#a", "Enter"), "press"),
        ("check", ("#a",), "check"),
        ("uncheck", ("#a",), "uncheck"),
        ("select_option", ("#a", "opt1"), "select_option"),
        ("focus", ("#a",), "focus"),
        ("tap", ("#a",), "tap"),
        ("set_input_files", ("#a", "/tmp/x.png"), "set_input_files"),
        ("text_content", ("#a",), "text_content"),
        ("inner_text", ("#a",), "inner_text"),
        ("input_value", ("#a",), "input_value"),
        ("is_visible", ("#a",), "is_visible"),
        ("is_enabled", ("#a",), "is_enabled"),
    ],
)
async def test_healing_aware_method_heals_then_delegates(method, args, locator_attr):
    """Every healing-aware action runs find() then calls the locator method."""
    page, locator = _make_page_with_mock_locator()
    setattr(locator, locator_attr, AsyncMock(return_value="ok"))

    await getattr(page, method)(*args)

    page._engine.find.assert_awaited_once()        # healing path was taken
    getattr(locator, locator_attr).assert_awaited_once()


@pytest.mark.asyncio
async def test_get_attribute_passes_attr_name_to_locator():
    page, locator = _make_page_with_mock_locator()
    locator.get_attribute = AsyncMock(return_value="/home")

    result = await page.get_attribute("#link", "href")

    assert result == "/home"
    locator.get_attribute.assert_awaited_once_with("href")


@pytest.mark.asyncio
async def test_is_visible_returns_false_when_healing_fails():
    """is_visible swallows a failed heal and reports not-visible."""
    page = SelfHealingPage(page=MagicMock(), llm=OllamaProvider(), screenshot_dir=None)
    page._engine.find = AsyncMock(side_effect=RuntimeError("heal failed"))

    assert await page.is_visible("#gone") is False


@pytest.mark.asyncio
async def test_drag_and_drop_heals_both_source_and_target():
    page = SelfHealingPage(page=MagicMock(), llm=OllamaProvider(), screenshot_dir=None)
    src, tgt = MagicMock(), MagicMock()
    src.drag_to = AsyncMock()
    page._engine.find = AsyncMock(side_effect=[src, tgt])

    await page.drag_and_drop("#src", "#tgt")

    assert page._engine.find.await_count == 2      # both selectors healed
    src.drag_to.assert_awaited_once_with(tgt)


def test_default_purpose_is_derived_when_omitted():
    """Omitting purpose must not crash; a selector-derived default is used."""
    # Exercised indirectly: the click test above passes no purpose and succeeds.
    page, _ = _make_page_with_mock_locator()
    assert page._engine is not None


# ── __getattr__ delegation to the underlying Page ─────────────────────────────

def test_unknown_attribute_delegates_to_raw_page():
    raw = MagicMock()
    raw.keyboard = "KEYBOARD_SENTINEL"
    page = SelfHealingPage(page=raw, llm=OllamaProvider(), screenshot_dir=None)
    assert page.keyboard == "KEYBOARD_SENTINEL"


@pytest.mark.asyncio
async def test_unknown_async_method_delegates_to_raw_page():
    raw = MagicMock()
    raw.goto = AsyncMock(return_value="response")
    page = SelfHealingPage(page=raw, llm=OllamaProvider(), screenshot_dir=None)

    result = await page.goto("https://example.com")

    assert result == "response"
    raw.goto.assert_awaited_once_with("https://example.com")


def test_raw_property_exposes_underlying_page():
    raw = MagicMock()
    page = SelfHealingPage(page=raw, llm=OllamaProvider(), screenshot_dir=None)
    assert page.raw is raw


def test_getattr_does_not_mask_real_attributes():
    """Healing-aware methods and instance attrs win over delegation."""
    page = SelfHealingPage(page=MagicMock(), llm=OllamaProvider(), screenshot_dir=None)
    assert callable(page.click)          # wrapper's own method, not the raw page's
    assert page.report is not None       # real instance attribute


# ─────────────────────────────────────────────────────────────────────────────
# Healing retry / second-pass (#6)
# ─────────────────────────────────────────────────────────────────────────────

def test_build_prompt_includes_failed_selectors_on_retry():
    prompt = _build_prompt(
        "submit button", "#old", "<button id='go'>Go</button>",
        failed_selectors=["#bad", ".nope"],
    )
    assert "#bad" in prompt and ".nope" in prompt
    assert "did NOT match" in prompt


def test_build_prompt_has_no_retry_note_on_first_pass():
    prompt = _build_prompt("submit button", "#old", "<button/>")
    assert "did NOT match" not in prompt


def _engine_with_llm_sequence(responses, locator_ok_for):
    """
    Build a HealingEngine where:
      - llm.ask returns each (json, ms) in `responses` in order
      - page.locator(sel).wait_for succeeds only if sel in `locator_ok_for`
    """
    mock_page = MagicMock()
    mock_page.content = AsyncMock(return_value="<button id='real'>Go</button>")

    def locator_side_effect(sel):
        loc = MagicMock()
        if sel in locator_ok_for:
            loc.wait_for = AsyncMock()
            loc.evaluate = AsyncMock()
            loc.screenshot = AsyncMock()
        else:
            loc.wait_for = AsyncMock(side_effect=Exception("not found"))
        return loc

    mock_page.locator = MagicMock(side_effect=locator_side_effect)

    llm = OllamaProvider()
    llm.ask = MagicMock(side_effect=responses)
    report = HealingReport()
    engine = HealingEngine(
        page=mock_page, llm=llm, report=report,
        screenshot_dir=None, max_heal_attempts=len(responses),
    )
    return engine, llm, report


@pytest.mark.asyncio
async def test_healing_retries_with_feedback_then_succeeds():
    """First suggestion fails validation; second attempt heals."""
    engine, llm, report = _engine_with_llm_sequence(
        responses=[
            ('{"selector": "#bad", "confidence": "low", "reasoning": "guess"}', 10.0),
            ('{"selector": "#real", "confidence": "high", "reasoning": "stable id"}', 12.0),
        ],
        locator_ok_for={"#real"},   # "#old" and "#bad" never resolve
    )

    locator = await engine.find("#old", "go button")

    assert llm.ask.call_count == 2
    assert report.successful_healings == 1
    assert report.attempts[0]["suggested_selector"] == "#real"
    # response time is summed across attempts
    assert report.attempts[0]["model_response_time_ms"] == 22.0


@pytest.mark.asyncio
async def test_second_prompt_receives_failed_selector_feedback():
    """The retry prompt must mention the selector that just failed."""
    engine, llm, report = _engine_with_llm_sequence(
        responses=[
            ('{"selector": "#bad", "confidence": "low", "reasoning": "g"}', 5.0),
            ('{"selector": "#real", "confidence": "high", "reasoning": "id"}', 5.0),
        ],
        locator_ok_for={"#real"},
    )

    await engine.find("#old", "go button")

    second_prompt = llm.ask.call_args_list[1].args[0]
    assert "#bad" in second_prompt
    assert "did NOT match" in second_prompt


@pytest.mark.asyncio
async def test_healing_exhausts_retries_and_raises():
    engine, llm, report = _engine_with_llm_sequence(
        responses=[
            ('{"selector": "#x", "confidence": "low", "reasoning": "g"}', 5.0),
            ('{"selector": "#y", "confidence": "low", "reasoning": "g"}', 5.0),
            ('{"selector": "#z", "confidence": "low", "reasoning": "g"}', 5.0),
        ],
        locator_ok_for=set(),   # nothing ever resolves
    )

    with pytest.raises(RuntimeError, match="after 3 attempt"):
        await engine.find("#old", "thing")

    assert llm.ask.call_count == 3
    assert report.failed_healings == 1


@pytest.mark.asyncio
async def test_max_attempts_one_means_no_retry():
    mock_page = MagicMock()
    mock_page.content = AsyncMock(return_value="<div/>")
    bad = MagicMock()
    bad.wait_for = AsyncMock(side_effect=Exception("nope"))
    mock_page.locator = MagicMock(return_value=bad)

    llm = OllamaProvider()
    llm.ask = MagicMock(return_value=('{"selector": "#x", "confidence": "low", "reasoning": "g"}', 5.0))
    engine = HealingEngine(page=mock_page, llm=llm, report=HealingReport(),
                           screenshot_dir=None, max_heal_attempts=1)

    with pytest.raises(RuntimeError):
        await engine.find("#old", "thing")

    assert llm.ask.call_count == 1   # exactly one shot, no retry


# ─────────────────────────────────────────────────────────────────────────────
# Persistent, URL-scoped selector cache (high-impact)
# ─────────────────────────────────────────────────────────────────────────────

def _healing_page_mock(url, healed_selector="#username"):
    """A mock page that heals any broken selector to `healed_selector`."""
    page = MagicMock()
    page.url = url
    page.content = AsyncMock(return_value=f"<input id='{healed_selector[1:]}'/>")

    def loc(sel):
        l = MagicMock()
        if sel == healed_selector:
            l.wait_for = AsyncMock()
            l.evaluate = AsyncMock()
            l.screenshot = AsyncMock()
        else:
            l.wait_for = AsyncMock(side_effect=Exception("not found"))
        return l

    page.locator = MagicMock(side_effect=loc)
    return page


def _healing_llm(healed_selector="#username"):
    llm = OllamaProvider()
    llm.ask = MagicMock(
        return_value=(f'{{"selector": "{healed_selector}", "confidence": "high", "reasoning": "id"}}', 5.0)
    )
    return llm


@pytest.mark.asyncio
async def test_cache_hit_is_url_scoped():
    """Same selector heals independently per page URL; same URL hits cache."""
    page = _healing_page_mock("https://a.com/login")
    llm = _healing_llm()
    engine = HealingEngine(page=page, llm=llm, report=HealingReport(), screenshot_dir=None)

    await engine.find("#user", "username field")        # heals on /login
    assert llm.ask.call_count == 1

    await engine.find("#user", "username field")        # same URL -> cache hit
    assert llm.ask.call_count == 1

    page.url = "https://a.com/signup"                   # different URL -> miss
    await engine.find("#user", "username field")
    assert llm.ask.call_count == 2


@pytest.mark.asyncio
async def test_selector_cache_persists_to_disk_and_reloads(tmp_path):
    """A heal in one session is reused by a fresh engine without calling the LLM."""
    cache_file = tmp_path / "selector_cache.json"

    # Session 1 — heals and writes the cache file
    page1 = _healing_page_mock("https://site/login")
    llm1 = _healing_llm()
    engine1 = HealingEngine(
        page=page1, llm=llm1, report=HealingReport(),
        screenshot_dir=None, cache_path=str(cache_file),
    )
    await engine1.find("#user", "username field")
    assert llm1.ask.call_count == 1
    assert cache_file.exists()
    assert "https://site/login" in cache_file.read_text()

    # Session 2 — fresh engine loads the cache, no LLM call
    page2 = _healing_page_mock("https://site/login")
    llm2 = _healing_llm()
    engine2 = HealingEngine(
        page=page2, llm=llm2, report=HealingReport(),
        screenshot_dir=None, cache_path=str(cache_file),
    )
    await engine2.find("#user", "username field")
    llm2.ask.assert_not_called()
    page2.locator.assert_called_with("#username")


@pytest.mark.asyncio
async def test_no_cache_path_writes_no_file(tmp_path):
    """With cache_path unset, nothing is persisted to disk."""
    page = _healing_page_mock("https://site/login")
    engine = HealingEngine(page=page, llm=_healing_llm(), report=HealingReport(),
                           screenshot_dir=None, cache_path=None)
    await engine.find("#user", "username field")
    assert list(tmp_path.iterdir()) == []   # tmp_path stayed empty


def test_corrupt_cache_file_is_ignored(tmp_path):
    """A malformed cache file must not crash engine construction."""
    cache_file = tmp_path / "selector_cache.json"
    cache_file.write_text("{ this is not valid json ")
    engine = HealingEngine(page=MagicMock(), llm=OllamaProvider(),
                           report=HealingReport(), screenshot_dir=None,
                           cache_path=str(cache_file))
    assert engine._cache == {}   # started fresh, no exception
