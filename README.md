# 🛠 Self-Healing Test Automation Framework

> A Playwright wrapper that uses a **local LLM (Llama 3 via Ollama)** to automatically fix broken CSS/XPath selectors — no cloud APIs, no flaky CI pipelines.

---

## The Problem

UI changes break test selectors constantly:

```
TimeoutError: page.click: Timeout 30000ms exceeded.
  waiting for selector "#submit-btn"
```

The button still exists — it's just `[data-testid="login-submit"]` now. A human would fix it in 10 seconds. But at 3 AM in CI, it blocks your entire pipeline.

---

## How It Works

```
Test runs selector  →  TimeoutError  →  DOM snapshot captured
        ↓
  DOM compressed (scripts/styles stripped, ~8KB)
        ↓
  Prompt sent to local Ollama LLM (Llama 3)
        ↓
  LLM returns: { "selector": "#new-id", "confidence": "high" }
        ↓
  New selector validated in Playwright
        ↓
  Test continues ✅  +  Result cached for reuse
```

---

## Project Structure

```
self-healing-framework/
├── src/
│   ├── healer/
│   │   ├── healing_engine.py    # Core: LLM client, DOM compression, healing logic
│   │   └── page_wrapper.py      # SelfHealingPage: drop-in Playwright Page replacement
│   ├── tests/
│   │   ├── test_healing_examples.py   # Integration tests with intentionally stale selectors
│   │   └── test_unit.py               # Unit tests (no browser/LLM required)
│   └── conftest.py              # pytest fixtures, CLI options, report hook
├── docker/
│   ├── Dockerfile               # Test runner image (Playwright + Python)
│   └── docker-compose.yml       # Ollama + init + test runner
├── reports/                     # JSON healing reports written here
├── requirements.txt
├── pytest.ini
└── README.md
```

---

## Quickstart

### Option 1: Unit tests only (no browser or LLM needed — easiest to start)

```bash
pip install -r requirements.txt
playwright install chromium
PYTHONPATH=src pytest src/tests/test_unit.py -v
```

### Option 2: Full integration tests (requires Ollama running locally)

```bash
# Install and start Ollama
brew install ollama        # or: curl -fsSL https://ollama.com/install.sh | sh
ollama pull llama3         # ~4GB download

# Run the tests
PYTHONPATH=src pytest src/tests/ -v \
  --ollama-url=http://localhost:11434 \
  --ollama-model=llama3
```

### Option 3: Docker (everything bundled)

```bash
docker compose -f docker/docker-compose.yml up --build
# Reports land in ./reports/healing_report_<timestamp>.json
```

---

## Writing Your Own Healing Tests

Replace `page` with `SelfHealingPage`. Add a `purpose` string to every interaction:

```python
from healer.page_wrapper import SelfHealingPage

async def test_checkout(healing_page: SelfHealingPage):
    await healing_page.goto("https://myapp.com/checkout")

    # Selector is stale — LLM will find the real one
    await healing_page.click(
        selector="button#old-checkout-id",
        purpose="checkout submit button in the cart summary",
    )

    await healing_page.fill(
        selector="input.card-num",
        value="4242424242424242",
        purpose="credit card number input in payment form",
    )
```

**Tips for better healing:**
- Be specific in `purpose`: *"blue submit button in the login modal"* > *"button"*
- Use `data-testid` attributes in your app for stable baseline selectors
- The LLM favors `data-testid` > `aria-label` > `id` > semantic CSS

---

## CLI Options

| Flag | Default | Description |
|------|---------|-------------|
| `--ollama-url` | `http://localhost:11434` | Ollama server endpoint |
| `--ollama-model` | `llama3` | Model name (also works with `mistral`, `codellama`) |
| `--healing-report-dir` | `reports` | Where to write JSON reports |
| `--headless` | `true` | Run browser headless |

---

## Healing Report

After each run, a JSON report is written:

```json
{
  "total_healings_attempted": 3,
  "successful_healings": 3,
  "failed_healings": 0,
  "attempts": [
    {
      "original_selector": "#user-name",
      "element_purpose": "username input field on login form",
      "suggested_selector": "#username",
      "success": true,
      "timestamp": "2024-01-15T10:23:45.123456",
      "model_response_time_ms": 1840.5,
      "dom_size_chars": 4231
    }
  ]
}
```

---

## Architecture Decisions

| Decision | Rationale |
|----------|-----------|
| **Local LLM (Ollama)** | No API keys, no data leakage, works offline in CI |
| **DOM compression** | Strips scripts/styles, keeps semantic attrs. Fits in LLM context (~8KB) |
| **Selector caching** | Avoids repeated LLM calls for the same broken selector in one run |
| **Confidence scores** | LLM self-reports certainty; useful for alerting on `low` confidence heals |
| **`purpose` string** | Natural language > brittle heuristics. Tells LLM *why* you want the element |

---

## Extending

- **Swap the LLM**: Change `--ollama-model=mistral` or point `ollama_url` at any OpenAI-compatible endpoint
- **Persist the cache**: Serialize `engine._cache` to disk between runs to avoid healing the same selectors repeatedly
- **Alert on low confidence**: Check `attempt["confidence"] == "low"` in the report and open a GitHub issue automatically
- **Visual diff**: Take a screenshot before/after healing for debugging
