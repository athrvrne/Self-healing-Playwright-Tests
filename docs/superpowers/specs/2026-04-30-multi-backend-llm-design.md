# Multi-Backend LLM Provider Design

**Date:** 2026-04-30
**Status:** Approved

## Problem

The framework is tightly coupled to Ollama (local LLM). Developers without sufficient RAM or who prefer not to run a local model have no alternative. Adding a provider abstraction allows switching between local and cloud backends without changing test code.

## Goals

- Support Ollama (local) and Anthropic Claude (cloud) as interchangeable LLM backends
- Ollama remains the default — no behavior change for existing users
- API key supplied via CLI flag or `ANTHROPIC_API_KEY` env var (flag takes precedence)
- Provider selection via `--llm-provider` flag: `ollama` | `anthropic` | `auto`
- Healing report records which provider was used per attempt

## Non-Goals

- OpenAI, Azure OpenAI, or Google Gemini support (not in scope)
- Persisting provider config to disk between runs
- Streaming responses

---

## Architecture

The change is isolated to three files: `healing_engine.py`, `page_wrapper.py`, and `conftest.py`. No test files change.

```
healing_engine.py
├── LLMProvider (Protocol)       — ask(prompt) → (str, float) + is_available() → bool
├── OllamaProvider               — renamed OllamaClient, same logic
├── AnthropicProvider            — new, wraps anthropic Python SDK
├── create_provider()            — factory: resolves provider from config
└── HealingEngine                — accepts LLMProvider instead of ollama_url/model

conftest.py                      — new CLI flags, calls create_provider(), passes llm= down
page_wrapper.py                  — passes llm= through to HealingEngine
```

---

## Provider Selection Logic

```
--llm-provider default = "ollama"

ollama    → OllamaProvider always
anthropic → AnthropicProvider always
auto      → AnthropicProvider if ANTHROPIC_API_KEY is set (env or flag), else OllamaProvider
```

Developers who never set new flags get identical behavior to today.

---

## New CLI Flags

| Flag | Default | Description |
|------|---------|-------------|
| `--llm-provider` | `ollama` | `ollama` \| `anthropic` \| `auto` |
| `--anthropic-model` | `claude-haiku-4-5-20251001` | Any Claude model ID |
| `--anthropic-api-key` | `None` | Falls back to `ANTHROPIC_API_KEY` env var |

Existing flags (`--ollama-url`, `--ollama-model`, `--healing-report-dir`, `--screenshot-dir`, `--headless`) are unchanged.

### Usage Examples

```bash
# Default — identical to today
pytest src/tests/ -v

# Explicit Anthropic via flag
pytest src/tests/ -v \
  --llm-provider=anthropic \
  --anthropic-model=claude-haiku-4-5-20251001 \
  --anthropic-api-key=sk-ant-...

# Explicit Anthropic via env var
ANTHROPIC_API_KEY=sk-ant-... pytest src/tests/ -v --llm-provider=anthropic

# Auto-detect
ANTHROPIC_API_KEY=sk-ant-... pytest src/tests/ -v --llm-provider=auto
```

---

## Component Details

### `LLMProvider` Protocol

```python
class LLMProvider(Protocol):
    def ask(self, prompt: str, timeout: int = 60) -> tuple[str, float]: ...
    def is_available(self) -> bool: ...
```

### `OllamaProvider`

Rename of existing `OllamaClient`. No logic changes.

### `AnthropicProvider`

- Uses `anthropic` Python SDK Messages API
- `max_tokens=256` (healing JSON response is small — keeps cost low)
- `is_available()` returns `True` if the API key is non-empty (no HTTP call — Anthropic charges per request)
- Returns `(response_text, elapsed_ms)` matching the Protocol

### `SelfHealingPage` constructor

**Before:**
```python
def __init__(self, page, ollama_url, model, report, screenshot_dir)
```

**After:**
```python
def __init__(self, page, llm: LLMProvider, report, screenshot_dir)
```

### `create_provider()`

Factory function called once in `conftest.py`:

```python
def create_provider(
    provider: str,           # "ollama" | "anthropic" | "auto"
    ollama_url: str,
    ollama_model: str,
    anthropic_api_key: str | None,
    anthropic_model: str,
) -> LLMProvider:
```

### `HealingEngine` constructor

**Before:**
```python
def __init__(self, page, ollama_url, model, report, screenshot_dir)
```

**After:**
```python
def __init__(self, page, llm: LLMProvider, report, screenshot_dir)
```

### `HealingAttempt` report field addition

Add `provider: str` field (e.g. `"ollama"` or `"anthropic"`) so the JSON report records which backend was used per healing attempt.

---

## Dependencies

Add to `requirements.txt`:
```
anthropic>=0.40.0
```

---

## Backward Compatibility

- Default `--llm-provider=ollama` means zero behavior change for existing users
- `HealingEngine` and `SelfHealingPage` constructor signatures change — any direct instantiation outside of `conftest.py` must pass `llm=` instead of `ollama_url`/`model`
- The `HealingAttempt` JSON report gains one new field (`provider`) — additive, not breaking
