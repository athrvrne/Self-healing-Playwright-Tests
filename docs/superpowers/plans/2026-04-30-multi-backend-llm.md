# Multi-Backend LLM Provider Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the hardcoded Ollama dependency in `HealingEngine` with a pluggable `LLMProvider` abstraction, and add Anthropic Claude as a second backend selectable via `--llm-provider` CLI flag.

**Architecture:** A `LLMProvider` Protocol defines the `ask()` / `is_available()` interface. `OllamaProvider` (renamed from `OllamaClient`) and new `AnthropicProvider` implement it. A `create_provider()` factory reads CLI config and returns the right instance. `HealingEngine` and `SelfHealingPage` accept `llm: LLMProvider` and are otherwise unchanged.

**Tech Stack:** Python 3.11+, pytest, `anthropic>=0.40.0` SDK, `httpx` (already present for Ollama).

---

## Prerequisite Note: Module Name

The actual package directory is `src/self_healer/` but existing imports in `conftest.py` and `test_unit.py` use `from healer.*`. These imports are broken and will be corrected to `from self_healer.*` throughout this plan.

---

## File Map

| File | Action | What changes |
|------|--------|-------------|
| `src/self_healer/healing_engine.py` | Modify | Add `LLMProvider` Protocol, rename `OllamaClient`→`OllamaProvider`, add `AnthropicProvider`, add `create_provider()`, add `provider` field to `HealingAttempt`, update `HealingEngine.__init__` |
| `src/self_healer/page_wrapper.py` | Modify | Accept `llm: LLMProvider` instead of `ollama_url`/`model` |
| `src/conftest.py` | Modify | Add `--llm-provider`, `--anthropic-model`, `--anthropic-api-key` flags; call `create_provider()`; pass `llm=` |
| `src/tests/test_unit.py` | Modify | Fix imports, update engine construction, add tests for new providers and factory |
| `requirements.txt` | Modify | Add `anthropic>=0.40.0` |

---

## Task 1: Fix imports and rename `OllamaClient` → `OllamaProvider`; add `LLMProvider` Protocol

**Files:**
- Modify: `src/self_healer/healing_engine.py`
- Modify: `src/tests/test_unit.py`

- [ ] **Step 1: Update test imports to use `self_healer` and `OllamaProvider`**

Replace the top of `src/tests/test_unit.py`:

```python
"""
Unit tests for the healing engine internals.
No Playwright / Ollama required — uses mocks.
"""
import json
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from self_healer.healing_engine import (
    _compress_dom,
    _extract_json,
    _build_prompt,
    HealingEngine,
    HealingReport,
    OllamaProvider,
)
```

Also update the `OllamaClient` reference at line ~115:

```python
def test_ollama_provider_unavailable():
    provider = OllamaProvider(base_url="http://localhost:99999")
    assert provider.is_available() is False
```

(Delete the old `test_ollama_client_unavailable` function and replace it with the one above.)

- [ ] **Step 2: Run tests to confirm they fail on the missing name**

```bash
cd "/Users/atharvarane/Desktop/Projects/Self-healing Playwright tests"
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | head -30
```

Expected: `ImportError: cannot import name 'OllamaProvider' from 'self_healer.healing_engine'`

- [ ] **Step 3: Add `LLMProvider` Protocol and rename `OllamaClient` → `OllamaProvider` in `healing_engine.py`**

Add the `typing` imports at the top of the file (replace existing `from typing import Optional`):

```python
from typing import Optional, Protocol, runtime_checkable
```

Replace the entire `# ── Ollama client ─────────────────────────────────────────────────────────────` section:

```python
# ── LLM provider protocol ─────────────────────────────────────────────────────

@runtime_checkable
class LLMProvider(Protocol):
    name: str

    def ask(self, prompt: str, timeout: int = 60) -> tuple[str, float]: ...
    def is_available(self) -> bool: ...


# ── Ollama provider ───────────────────────────────────────────────────────────

class OllamaProvider:
    """Thin client for the Ollama local LLM API."""

    name = "ollama"

    def __init__(self, base_url: str = "http://localhost:11434", model: str = "qwen2.5-coder:3b"):
        self.base_url = base_url.rstrip("/")
        self.model = model

    def ask(self, prompt: str, timeout: int = 60) -> tuple[str, float]:
        payload = {"model": self.model, "prompt": prompt, "stream": False}
        start = time.perf_counter()
        with httpx.Client(timeout=timeout) as client:
            response = client.post(f"{self.base_url}/api/generate", json=payload)
            response.raise_for_status()
        elapsed_ms = (time.perf_counter() - start) * 1000
        return response.json().get("response", ""), elapsed_ms

    def is_available(self) -> bool:
        try:
            with httpx.Client(timeout=5) as client:
                r = client.get(f"{self.base_url}/api/tags")
                return r.status_code == 200
        except Exception:
            return False
```

Also add `OllamaClient = OllamaProvider` as a backwards-compat alias immediately after the class (in case anything else references it):

```python
OllamaClient = OllamaProvider  # backwards-compat alias
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -20
```

Expected: all existing tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/self_healer/healing_engine.py src/tests/test_unit.py
git commit -m "refactor: rename OllamaClient to OllamaProvider, add LLMProvider Protocol"
```

---

## Task 2: Add `provider` field to `HealingAttempt`

**Files:**
- Modify: `src/self_healer/healing_engine.py`
- Modify: `src/tests/test_unit.py`

- [ ] **Step 1: Write failing test**

Add this test to `src/tests/test_unit.py` inside the `# HealingReport` section:

```python
def test_healing_attempt_has_provider_field():
    from self_healer.healing_engine import HealingAttempt
    attempt = HealingAttempt(
        original_selector="#a",
        element_purpose="btn",
        suggested_selector="#b",
        success=True,
        provider="anthropic",
    )
    data = json.loads(HealingReport().to_json() or "{}")
    report = HealingReport()
    report.record(attempt)
    result = json.loads(report.to_json())
    assert result["attempts"][0]["provider"] == "anthropic"
```

- [ ] **Step 2: Run test to confirm it fails**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py::test_healing_attempt_has_provider_field -v
```

Expected: `TypeError: HealingAttempt.__init__() got an unexpected keyword argument 'provider'`

- [ ] **Step 3: Add `provider` field to `HealingAttempt` dataclass**

In `src/self_healer/healing_engine.py`, add `provider` as the last field of `HealingAttempt`:

```python
@dataclass
class HealingAttempt:
    original_selector: str
    element_purpose: str
    suggested_selector: str
    success: bool
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    model_response_time_ms: float = 0.0
    dom_size_chars: int = 0
    screenshot_before: str = ""
    screenshot_after: str = ""
    screenshot_element: str = ""
    provider: str = "ollama"
```

- [ ] **Step 4: Run test to verify it passes**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -20
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/self_healer/healing_engine.py src/tests/test_unit.py
git commit -m "feat: add provider field to HealingAttempt report"
```

---

## Task 3: Update `HealingEngine` to accept `llm: LLMProvider`

**Files:**
- Modify: `src/self_healer/healing_engine.py`
- Modify: `src/self_healer/page_wrapper.py`
- Modify: `src/tests/test_unit.py`

- [ ] **Step 1: Update tests that construct `HealingEngine` directly**

In `src/tests/test_unit.py`, update `test_healing_engine_uses_cache` and `test_healing_engine_no_healing_needed`:

```python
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
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py::test_healing_engine_uses_cache src/tests/test_unit.py::test_healing_engine_no_healing_needed -v
```

Expected: `TypeError: HealingEngine.__init__() got an unexpected keyword argument 'llm'`

- [ ] **Step 3: Update `HealingEngine.__init__` in `healing_engine.py`**

Replace the `HealingEngine.__init__` method:

```python
def __init__(
    self,
    page,
    llm: LLMProvider,
    report: Optional[HealingReport] = None,
    screenshot_dir: Optional[str] = "reports/screenshots",
):
    self.page = page
    self.llm = llm
    self.report = report or HealingReport()
    self._cache: dict[str, str] = {}
    self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else None
    if self.screenshot_dir:
        self.screenshot_dir.mkdir(parents=True, exist_ok=True)
```

In `_heal`, replace `self.ollama.ask(prompt)` with `self.llm.ask(prompt)`, and replace the `logger.info` line that references `self.ollama.model` with `self.llm.name`:

```python
logger.info(f"🤖 Querying {self.llm.name}...")
raw_response, elapsed_ms = self.llm.ask(prompt)
```

Also pass `provider=self.llm.name` when constructing `HealingAttempt` in `_heal`:

```python
attempt = HealingAttempt(
    original_selector=original_selector,
    element_purpose=purpose,
    suggested_selector=suggested_selector or "NONE",
    success=success,
    model_response_time_ms=round(elapsed_ms, 2),
    dom_size_chars=len(compressed_dom),
    screenshot_before=screenshot_before,
    screenshot_after=screenshot_after,
    screenshot_element=screenshot_element,
    provider=self.llm.name,
)
```

- [ ] **Step 4: Update `SelfHealingPage` in `page_wrapper.py`**

Replace the entire file content:

```python
"""
SelfHealingPage: A thin wrapper around Playwright's Page object that
automatically injects healing on every locator call.
"""
from typing import Optional
from playwright.async_api import Page

from .healing_engine import HealingEngine, HealingReport, LLMProvider


class SelfHealingPage:
    """
    Wraps a Playwright Page to provide automatic selector healing.

    Example:
        page = SelfHealingPage(
            raw_page,
            llm=OllamaProvider(),
            screenshot_dir="reports/screenshots",
        )
        await page.goto("https://example.com")
        await page.click("#old-btn", purpose="login button")
    """

    def __init__(
        self,
        page: Page,
        llm: LLMProvider,
        report: Optional[HealingReport] = None,
        screenshot_dir: Optional[str] = "reports/screenshots",
    ):
        self._page = page
        self.report = report or HealingReport()
        self._engine = HealingEngine(
            page=page,
            llm=llm,
            report=self.report,
            screenshot_dir=screenshot_dir,
        )

    # ── Passthrough properties ──────────────────────────────────────────────

    @property
    def url(self):
        return self._page.url

    # ── Healing-aware actions ───────────────────────────────────────────────

    async def click(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"clickable element matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.click(**kwargs)

    async def fill(self, selector: str, value: str, purpose: str = "", **kwargs):
        purpose = purpose or f"input field matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.fill(value, **kwargs)

    async def text_content(self, selector: str, purpose: str = "", **kwargs) -> str:
        purpose = purpose or f"element with text content matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.text_content(**kwargs)

    async def is_visible(self, selector: str, purpose: str = "") -> bool:
        purpose = purpose or f"visible element matching '{selector}'"
        try:
            locator = await self._engine.find(selector, purpose)
            return await locator.is_visible()
        except RuntimeError:
            return False

    async def get_attribute(self, selector: str, name: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element with attribute '{name}' matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.get_attribute(name, **kwargs)

    async def wait_for_selector(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element matching '{selector}'"
        return await self._engine.find(selector, purpose)

    # ── Standard Playwright passthrough ────────────────────────────────────

    async def goto(self, url: str, **kwargs):
        return await self._page.goto(url, **kwargs)

    async def wait_for_load_state(self, *args, **kwargs):
        return await self._page.wait_for_load_state(*args, **kwargs)

    async def screenshot(self, **kwargs):
        return await self._page.screenshot(**kwargs)

    async def content(self) -> str:
        return await self._page.content()

    async def title(self) -> str:
        return await self._page.title()

    async def close(self):
        return await self._page.close()

    @property
    def raw(self) -> Page:
        """Access the underlying Playwright Page directly."""
        return self._page
```

- [ ] **Step 5: Run all unit tests**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -25
```

Expected: all tests pass.

- [ ] **Step 6: Commit**

```bash
git add src/self_healer/healing_engine.py src/self_healer/page_wrapper.py src/tests/test_unit.py
git commit -m "refactor: HealingEngine and SelfHealingPage accept llm: LLMProvider"
```

---

## Task 4: Add `AnthropicProvider`

**Files:**
- Modify: `src/self_healer/healing_engine.py`
- Modify: `src/tests/test_unit.py`

- [ ] **Step 1: Write failing tests for `AnthropicProvider`**

First, add `AnthropicProvider` to the existing imports block at the top of `src/tests/test_unit.py`:

```python
from self_healer.healing_engine import (
    _compress_dom,
    _extract_json,
    _build_prompt,
    HealingEngine,
    HealingReport,
    OllamaProvider,
    AnthropicProvider,   # ← add this line
)
```

Then add the following tests at the end of `src/tests/test_unit.py`:

```python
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
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py::test_anthropic_provider_name -v
```

Expected: `ImportError: cannot import name 'AnthropicProvider'`

- [ ] **Step 3: Add `AnthropicProvider` to `healing_engine.py`**

Add this class after `OllamaClient = OllamaProvider` and before the `# ── DOM helpers` section:

```python
# ── Anthropic provider ────────────────────────────────────────────────────────

class AnthropicProvider:
    """Cloud LLM backend using the Anthropic Messages API."""

    name = "anthropic"

    def __init__(self, api_key: str, model: str = "claude-haiku-4-5-20251001"):
        self.api_key = api_key
        self.model = model

    def ask(self, prompt: str, timeout: int = 60) -> tuple[str, float]:
        import anthropic
        start = time.perf_counter()
        client = anthropic.Anthropic(api_key=self.api_key)
        message = client.messages.create(
            model=self.model,
            max_tokens=256,
            messages=[{"role": "user", "content": prompt}],
        )
        elapsed_ms = (time.perf_counter() - start) * 1000
        return message.content[0].text, elapsed_ms

    def is_available(self) -> bool:
        return bool(self.api_key)
```

- [ ] **Step 4: Run all tests to verify they pass**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -25
```

Expected: all tests pass (the `ask` test uses monkeypatch so no real API call is made).

- [ ] **Step 5: Commit**

```bash
git add src/self_healer/healing_engine.py src/tests/test_unit.py
git commit -m "feat: add AnthropicProvider for Claude cloud backend"
```

---

## Task 5: Add `create_provider()` factory

**Files:**
- Modify: `src/self_healer/healing_engine.py`
- Modify: `src/tests/test_unit.py`

- [ ] **Step 1: Write failing tests for the factory**

First, add `create_provider` to the existing imports block at the top of `src/tests/test_unit.py`:

```python
from self_healer.healing_engine import (
    _compress_dom,
    _extract_json,
    _build_prompt,
    HealingEngine,
    HealingReport,
    OllamaProvider,
    AnthropicProvider,
    create_provider,    # ← add this line
)
```

Then add the following tests at the end of `src/tests/test_unit.py`:

```python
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
```

- [ ] **Step 2: Run tests to confirm they fail**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py::test_create_provider_ollama_explicit -v
```

Expected: `ImportError: cannot import name 'create_provider'`

- [ ] **Step 3: Add `create_provider()` to `healing_engine.py`**

Add this function after `AnthropicProvider` and before the `# ── DOM helpers` section:

```python
# ── Provider factory ──────────────────────────────────────────────────────────

def create_provider(
    provider: str = "ollama",
    ollama_url: str = "http://localhost:11434",
    ollama_model: str = "qwen2.5-coder:3b",
    anthropic_api_key: Optional[str] = None,
    anthropic_model: str = "claude-haiku-4-5-20251001",
) -> LLMProvider:
    import os
    resolved_key = anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY")

    if provider == "anthropic":
        if not resolved_key:
            raise ValueError(
                "Anthropic provider selected but no API key found. "
                "Set ANTHROPIC_API_KEY env var or pass --anthropic-api-key."
            )
        return AnthropicProvider(api_key=resolved_key, model=anthropic_model)

    if provider == "auto":
        if resolved_key:
            return AnthropicProvider(api_key=resolved_key, model=anthropic_model)
        return OllamaProvider(base_url=ollama_url, model=ollama_model)

    return OllamaProvider(base_url=ollama_url, model=ollama_model)
```

- [ ] **Step 4: Run all tests to verify they pass**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -30
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add src/self_healer/healing_engine.py src/tests/test_unit.py
git commit -m "feat: add create_provider() factory with auto-detect logic"
```

---

## Task 6: Update `conftest.py` with new CLI flags

**Files:**
- Modify: `src/conftest.py`

- [ ] **Step 1: Replace `src/conftest.py` with updated version**

```python
"""
pytest fixtures for the Self-Healing Framework.
"""
import json
import pytest
import pytest_asyncio
from pathlib import Path
from datetime import datetime
from playwright.async_api import async_playwright

from self_healer.page_wrapper import SelfHealingPage
from self_healer.healing_engine import HealingReport, create_provider


# ── CLI options ───────────────────────────────────────────────────────────────

def pytest_addoption(parser):
    parser.addoption("--ollama-url", default="http://localhost:11434")
    parser.addoption("--ollama-model", default="qwen2.5-coder:3b")
    parser.addoption("--llm-provider", default="ollama",
                     choices=["ollama", "anthropic", "auto"],
                     help="LLM backend to use for healing")
    parser.addoption("--anthropic-model", default="claude-haiku-4-5-20251001",
                     help="Anthropic Claude model ID")
    parser.addoption("--anthropic-api-key", default=None,
                     help="Anthropic API key (falls back to ANTHROPIC_API_KEY env var)")
    parser.addoption("--healing-report-dir", default="reports")
    parser.addoption("--screenshot-dir", default="reports/screenshots",
                     help="Directory for BEFORE/AFTER/ELEMENT healing screenshots")
    parser.addoption("--headless", default="true")


# ── Session-scoped report ─────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def healing_report():
    return HealingReport()


# ── Per-test browser + healing page ──────────────────────────────────────────

@pytest_asyncio.fixture
async def healing_page(request, healing_report):
    ollama_url      = request.config.getoption("--ollama-url")
    ollama_model    = request.config.getoption("--ollama-model")
    llm_provider    = request.config.getoption("--llm-provider")
    anthropic_model = request.config.getoption("--anthropic-model")
    anthropic_key   = request.config.getoption("--anthropic-api-key")
    screenshot_dir  = request.config.getoption("--screenshot-dir")
    headless        = request.config.getoption("--headless").lower() != "false"

    llm = create_provider(
        provider=llm_provider,
        ollama_url=ollama_url,
        ollama_model=ollama_model,
        anthropic_api_key=anthropic_key,
        anthropic_model=anthropic_model,
    )

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context()
        raw_page = await context.new_page()

        page = SelfHealingPage(
            page=raw_page,
            llm=llm,
            report=healing_report,
            screenshot_dir=screenshot_dir,
        )

        yield page

        await context.close()
        await browser.close()


# ── Global report reference for terminal summary ──────────────────────────────

_GLOBAL_REPORT: HealingReport = None


@pytest.fixture(scope="session", autouse=True)
def _init_global_report(healing_report):
    global _GLOBAL_REPORT
    _GLOBAL_REPORT = healing_report
    yield


def pytest_terminal_summary(terminalreporter, exitstatus, config):
    global _GLOBAL_REPORT
    if _GLOBAL_REPORT is None or _GLOBAL_REPORT.total_healings_attempted == 0:
        return

    report_dir = Path(config.getoption("--healing-report-dir", default="reports"))
    screenshot_dir = Path(config.getoption("--screenshot-dir", default="reports/screenshots"))
    report_dir.mkdir(parents=True, exist_ok=True)

    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    report_path = report_dir / f"healing_report_{ts}.json"
    report_path.write_text(_GLOBAL_REPORT.to_json())

    terminalreporter.write_sep("=", "Self-Healing Report")
    terminalreporter.write_line(f"  Healings attempted : {_GLOBAL_REPORT.total_healings_attempted}")
    terminalreporter.write_line(f"  ✅ Successful       : {_GLOBAL_REPORT.successful_healings}")
    terminalreporter.write_line(f"  ❌ Failed           : {_GLOBAL_REPORT.failed_healings}")
    terminalreporter.write_line(f"  📄 Report           : {report_path}")
    terminalreporter.write_line(f"  📸 Screenshots      : {screenshot_dir}/")
    terminalreporter.write_line("")
    terminalreporter.write_line("  Screenshot naming convention:")
    terminalreporter.write_line("    BEFORE_<selector>_<ts>.png   — broken state")
    terminalreporter.write_line("    AFTER_<selector>_<ts>.png    — healed (element highlighted red)")
    terminalreporter.write_line("    ELEMENT_<selector>_<ts>.png  — tight crop of healed element")
    terminalreporter.write_line("    FAILED_<selector>_<ts>.png   — when healing itself fails")
```

- [ ] **Step 2: Run unit tests to confirm conftest changes don't break them**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v 2>&1 | tail -20
```

Expected: all tests pass.

- [ ] **Step 3: Commit**

```bash
git add src/conftest.py
git commit -m "feat: add --llm-provider, --anthropic-model, --anthropic-api-key CLI flags"
```

---

## Task 7: Add `anthropic` to `requirements.txt`

**Files:**
- Modify: `requirements.txt`

- [ ] **Step 1: Add the dependency**

In `requirements.txt`, add after the `# HTTP client for Ollama` section:

```
# Anthropic Claude cloud backend (optional — only needed for --llm-provider=anthropic)
anthropic>=0.40.0
```

- [ ] **Step 2: Install and verify**

```bash
pip install -r "/Users/atharvarane/Desktop/Projects/Self-healing Playwright tests/requirements.txt"
```

Expected: `anthropic` installs without errors.

- [ ] **Step 3: Verify `AnthropicProvider` import works end-to-end**

```bash
cd "/Users/atharvarane/Desktop/Projects/Self-healing Playwright tests"
PYTHONPATH=src python -c "from self_healer.healing_engine import AnthropicProvider; print('OK')"
```

Expected: `OK`

- [ ] **Step 4: Run full unit test suite one final time**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v
```

Expected: all tests pass.

- [ ] **Step 5: Commit**

```bash
git add requirements.txt
git commit -m "chore: add anthropic>=0.40.0 dependency for cloud LLM backend"
```

---

## Final Smoke Test

- [ ] **Verify default behavior is unchanged (Ollama path)**

```bash
PYTHONPATH=src pytest src/tests/test_unit.py -v --tb=short
```

Expected: all pass, no regressions.

- [ ] **Verify `--llm-provider=anthropic` is rejected without a key**

```bash
PYTHONPATH=src python -c "
from self_healer.healing_engine import create_provider
try:
    create_provider(provider='anthropic', anthropic_api_key=None)
    print('FAIL: should have raised')
except ValueError as e:
    print('PASS:', e)
"
```

Expected: `PASS: Anthropic provider selected but no API key found...`

- [ ] **Verify `--llm-provider=auto` falls back to Ollama when no key set**

```bash
PYTHONPATH=src python -c "
import os; os.environ.pop('ANTHROPIC_API_KEY', None)
from self_healer.healing_engine import create_provider, OllamaProvider
p = create_provider(provider='auto')
print('PASS' if isinstance(p, OllamaProvider) else 'FAIL')
"
```

Expected: `PASS`
