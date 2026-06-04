"""
Accuracy test suite for the Self-Healing Framework.

Tests are structured in 3 tiers:
  1. DOM-only accuracy  — LLM given a DOM, expected selector known ahead of time
  2. Browser accuracy   — real Playwright page, selector intentionally broken
  3. Stress / edge cases — ambiguous DOMs, missing elements, deeply nested

Run with:
  PYTHONPATH=src pytest src/tests/test_accuracy.py -v \
    --ollama-model=qwen2.5-coder:3b \
    --tb=short
"""
import pytest
import pytest_asyncio
from playwright.async_api import async_playwright

from pytest_self_healer.healing_engine import (
    HealingEngine, HealingReport,
    _compress_dom, _build_prompt, _extract_json, OllamaProvider as OllamaClient
)
from pytest_self_healer.page_wrapper import SelfHealingPage


# ─────────────────────────────────────────────────────────────────────────────
# Helpers
# ─────────────────────────────────────────────────────────────────────────────

def llm_suggest(ollama_url, model, purpose, stale_selector, html) -> dict:
    """Ask the LLM directly and return parsed JSON — no browser involved."""
    client = OllamaClient(base_url=ollama_url, model=model)
    compressed = _compress_dom(html)
    prompt = _build_prompt(purpose, stale_selector, compressed)
    raw, elapsed_ms = client.ask(prompt)
    result = _extract_json(raw) or {}
    result["_elapsed_ms"] = round(elapsed_ms)
    result["_raw"] = raw
    return result


def score(results: list[dict]) -> tuple[int, int]:
    """Return (correct, total) from a list of accuracy results."""
    correct = sum(1 for r in results if r.get("matched"))
    return correct, len(results)


# ─────────────────────────────────────────────────────────────────────────────
# LEVEL 1: DOM-only LLM accuracy (no browser needed)
# ─────────────────────────────────────────────────────────────────────────────

LOGIN_HTML = """
<html><body>
  <form>
    <input id="username" name="username" type="text" placeholder="Username" aria-label="Username">
    <input id="password" name="password" type="password" placeholder="Password" aria-label="Password">
    <button data-testid="login-btn" type="submit">Login</button>
  </form>
</body></html>
"""

CHECKOUT_HTML = """
<html><body>
  <div class="cart-summary">
    <input id="promo-code" name="promo" placeholder="Promo code" aria-label="Promo code input">
    <button data-testid="apply-promo" class="btn-primary">Apply</button>
    <button data-testid="checkout-btn" class="btn-success">Proceed to Checkout</button>
  </div>
</body></html>
"""

SEARCH_HTML = """
<html><body>
  <header>
    <input id="search-input" name="q" type="search" aria-label="Search products" placeholder="Search...">
    <button data-testid="search-submit" aria-label="Submit search">Search</button>
  </header>
</body></html>
"""

NAV_HTML = """
<html><body>
  <nav>
    <a href="/home" data-testid="nav-home" aria-label="Home">Home</a>
    <a href="/about" data-testid="nav-about" aria-label="About">About</a>
    <a href="/contact" data-testid="nav-contact" aria-label="Contact">Contact</a>
  </nav>
</body></html>
"""

# Each case: (html, stale_selector, purpose, expected_selectors_any_of)
DOM_ACCURACY_CASES = [
    (
        LOGIN_HTML,
        "#old-username-field",
        "username text input on login form",
        ["#username", "[name='username']", "[aria-label='Username']", "input[name='username']"],
    ),
    (
        LOGIN_HTML,
        "#old-password-field",
        "password input on login form",
        ["#password", "[name='password']", "[aria-label='Password']", "input[name='password']"],
    ),
    (
        LOGIN_HTML,
        ".submit-button",
        "login submit button",
        ["[data-testid='login-btn']", "button[type='submit']", "button[data-testid='login-btn']"],
    ),
    (
        CHECKOUT_HTML,
        "#coupon-input",
        "promo code input field in checkout",
        ["#promo-code", "[name='promo']", "[aria-label='Promo code input']"],
    ),
    (
        CHECKOUT_HTML,
        ".checkout-button",
        "proceed to checkout button",
        ["[data-testid='checkout-btn']", "button[data-testid='checkout-btn']"],
    ),
    (
        SEARCH_HTML,
        "#q",
        "search input field in the header",
        ["#search-input", "[name='q']", "[aria-label='Search products']"],
    ),
    (
        SEARCH_HTML,
        ".search-btn",
        "search submit button",
        ["[data-testid='search-submit']", "[aria-label='Submit search']"],
    ),
    (
        NAV_HTML,
        "a.nav-contact",
        "contact navigation link",
        ["[data-testid='nav-contact']", "[aria-label='Contact']", "a[href='/contact']"],
    ),
]


@pytest.mark.parametrize("html,stale,purpose,expected_any", DOM_ACCURACY_CASES,
                         ids=[f"case_{i+1}" for i in range(len(DOM_ACCURACY_CASES))])
def test_dom_accuracy(request, html, stale, purpose, expected_any):
    """
    LLM-only accuracy test: given a DOM and a stale selector,
    verify the LLM suggests one of the known-correct selectors.
    No browser, no Playwright — pure LLM evaluation.
    """
    ollama_url = request.config.getoption("--ollama-url")
    model = request.config.getoption("--ollama-model")

    result = llm_suggest(ollama_url, model, purpose, stale, html)
    suggested = result.get("selector", "")
    confidence = result.get("confidence", "unknown")
    elapsed = result.get("_elapsed_ms", 0)

    matched = any(exp in suggested or suggested in exp for exp in expected_any)

    print(f"\n  Stale     : {stale}")
    print(f"  Purpose   : {purpose}")
    print(f"  Suggested : {suggested}  [{confidence}]  ({elapsed}ms)")
    print(f"  Expected  : any of {expected_any}")
    print(f"  Result    : {'✅ PASS' if matched else '❌ FAIL'}")

    assert matched, (
        f"LLM suggested '{suggested}' but expected one of {expected_any}\n"
        f"Raw response: {result.get('_raw', '')[:300]}"
    )


# ─────────────────────────────────────────────────────────────────────────────
# LEVEL 2: Accuracy summary report across all DOM cases
# ─────────────────────────────────────────────────────────────────────────────

def test_overall_accuracy_score(request):
    """
    Runs all DOM accuracy cases and prints a summary score.
    Does NOT fail on individual misses — gives you an overall % instead.
    Useful for comparing models or prompt changes.
    """
    ollama_url = request.config.getoption("--ollama-url")
    model = request.config.getoption("--ollama-model")

    results = []
    for html, stale, purpose, expected_any in DOM_ACCURACY_CASES:
        result = llm_suggest(ollama_url, model, purpose, stale, html)
        suggested = result.get("selector", "")
        matched = any(exp in suggested or suggested in exp for exp in expected_any)
        results.append({
            "stale": stale,
            "suggested": suggested,
            "confidence": result.get("confidence"),
            "matched": matched,
            "elapsed_ms": result.get("_elapsed_ms"),
        })

    correct, total = score(results)
    accuracy_pct = round((correct / total) * 100, 1)

    print(f"\n{'='*55}")
    print(f"  Model   : {model}")
    print(f"  Score   : {correct}/{total}  ({accuracy_pct}%)")
    print(f"{'='*55}")
    for r in results:
        icon = "✅" if r["matched"] else "❌"
        print(f"  {icon}  {r['stale']:<30} → {r['suggested']}")
    print(f"{'='*55}\n")

    # Warn but don't hard-fail — this is a diagnostic test
    if accuracy_pct < 50:
        pytest.fail(f"Accuracy too low: {accuracy_pct}% — check your model or prompt")


# ─────────────────────────────────────────────────────────────────────────────
# LEVEL 3: Browser accuracy — real page, intentionally broken selectors
# ─────────────────────────────────────────────────────────────────────────────

# (stale_selector, purpose, validation_fn description, expected_tag_or_attr)
BROWSER_CASES = [
    (
        "#user-name",           # stale (correct is #username)
        "username input on login page",
        "input",
    ),
    (
        "#pass",                # stale (correct is #password)
        "password input on login page",
        "input",
    ),
    (
        "button[data-qa='login']",   # stale
        "login submit button",
        "button",
    ),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("stale,purpose,expected_tag", BROWSER_CASES,
                         ids=["username", "password", "login_btn"])
async def test_browser_healing_accuracy(request, stale, purpose, expected_tag):
    """
    Spins up a real browser, navigates to a live login page,
    and measures whether healing finds the correct element.
    """
    ollama_url = request.config.getoption("--ollama-url")
    model = request.config.getoption("--ollama-model")
    screenshot_dir = request.config.getoption("--screenshot-dir")

    report = HealingReport()

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        raw_page = await browser.new_page()
        page = SelfHealingPage(
            raw_page,
            ollama_url=ollama_url,
            model=model,
            report=report,
            screenshot_dir=screenshot_dir,
        )

        await page.goto("https://the-internet.herokuapp.com/login")
        await page.wait_for_load_state("networkidle")

        # This triggers healing
        locator = await page._engine.find(stale, purpose)
        tag = await locator.evaluate("el => el.tagName.toLowerCase()")

        await browser.close()

    assert tag == expected_tag, f"Expected <{expected_tag}> but healed element is <{tag}>"
    assert report.successful_healings == 1, "Healing did not succeed"

    attempt = report.attempts[0]
    print(f"\n  Stale     : {stale}")
    print(f"  Healed to : {attempt['suggested_selector']}")
    print(f"  Confidence: {attempt.get('confidence', 'n/a')}")
    print(f"  LLM time  : {attempt['model_response_time_ms']}ms")
    print(f"  ✅ PASS")


# ─────────────────────────────────────────────────────────────────────────────
# LEVEL 3b: Edge cases — what happens with ambiguous / missing elements
# ─────────────────────────────────────────────────────────────────────────────

AMBIGUOUS_HTML = """
<html><body>
  <button class="btn">Save</button>
  <button class="btn">Cancel</button>
  <button class="btn">Delete</button>
</body></html>
"""

EMPTY_HTML = """
<html><body>
  <div class="empty-state">No results found</div>
</body></html>
"""


def test_ambiguous_dom_still_returns_selector(request):
    """
    When DOM has multiple similar elements, LLM should still return
    a selector (even if not perfect) rather than crashing.
    """
    ollama_url = request.config.getoption("--ollama-url")
    model = request.config.getoption("--ollama-model")

    result = llm_suggest(ollama_url, model, "save button", ".old-save-btn", AMBIGUOUS_HTML)
    assert "selector" in result, "LLM must always return a selector key"
    assert len(result["selector"]) > 0, "Selector must not be empty"
    print(f"\n  Ambiguous DOM → suggested: {result['selector']} [{result.get('confidence')}]")


def test_empty_dom_returns_graceful_response(request):
    """
    When the target element simply doesn't exist in the DOM,
    LLM should return something — not crash or hang.
    """
    ollama_url = request.config.getoption("--ollama-url")
    model = request.config.getoption("--ollama-model")

    result = llm_suggest(ollama_url, model, "submit button", "#submit", EMPTY_HTML)
    # We don't assert correctness here — just that the LLM responds
    assert "selector" in result or "_raw" in result
    print(f"\n  Empty DOM → raw response: {result.get('_raw', '')[:150]}")
