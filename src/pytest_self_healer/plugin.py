"""
pytest-self-healer plugin entry point.

Registered via the `pytest11` entry point in pyproject.toml so pytest
loads this automatically — no conftest.py changes needed by users.
"""
import json
import pytest
import pytest_asyncio
from pathlib import Path
from datetime import datetime
from playwright.async_api import async_playwright

from .page_wrapper import SelfHealingPage
from .healing_engine import HealingReport, create_provider


# ── CLI options ───────────────────────────────────────────────────────────────

def pytest_addoption(parser):
    group = parser.getgroup("self-healer", "Self-Healing Playwright options")
    group.addoption(
        "--ollama-url",
        default="http://localhost:11434",
        help="Ollama server endpoint (default: http://localhost:11434)",
    )
    group.addoption(
        "--ollama-model",
        default="qwen2.5-coder:3b",
        help="Ollama model name (default: qwen2.5-coder:3b)",
    )
    group.addoption(
        "--llm-provider",
        default="ollama",
        choices=["ollama", "anthropic", "auto"],
        help="LLM backend to use for healing (default: ollama)",
    )
    group.addoption(
        "--anthropic-model",
        default="claude-haiku-4-5-20251001",
        help="Anthropic Claude model ID (default: claude-haiku-4-5-20251001)",
    )
    group.addoption(
        "--anthropic-api-key",
        default=None,
        help="Anthropic API key (falls back to ANTHROPIC_API_KEY env var)",
    )
    group.addoption(
        "--healing-report-dir",
        default="reports",
        help="Directory for JSON healing reports (default: reports/)",
    )
    group.addoption(
        "--screenshot-dir",
        default="reports/screenshots",
        help="Directory for BEFORE/AFTER/ELEMENT healing screenshots",
    )
    group.addoption(
        "--healing-max-attempts",
        type=int,
        default=2,
        help="How many times the LLM may retry a heal with feedback (default: 2)",
    )
    group.addoption(
        "--selector-cache-file",
        default="reports/selector_cache.json",
        help="Path to the persistent selector cache (default: reports/selector_cache.json)",
    )
    group.addoption(
        "--no-selector-cache",
        action="store_true",
        default=False,
        help="Disable the persistent selector cache for this run",
    )
    group.addoption(
        "--headless",
        default="true",
        help="Run browser headless: true or false (default: true)",
    )


# ── Session-scoped report ─────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def healing_report():
    """Accumulates all healing attempts across the test session."""
    return HealingReport()


# ── Per-test browser + healing page ──────────────────────────────────────────

@pytest_asyncio.fixture
async def healing_page(request, healing_report):
    """
    Drop-in replacement for Playwright's `page` fixture.
    Automatically heals broken CSS/XPath selectors using an LLM.

    Usage:
        async def test_login(healing_page):
            await healing_page.goto("https://example.com")
            await healing_page.click("#old-btn", purpose="login button")
    """
    ollama_url = request.config.getoption("--ollama-url")
    ollama_model = request.config.getoption("--ollama-model")
    llm_provider = request.config.getoption("--llm-provider")
    anthropic_model = request.config.getoption("--anthropic-model")
    anthropic_key = request.config.getoption("--anthropic-api-key")
    screenshot_dir = request.config.getoption("--screenshot-dir")
    max_heal_attempts = request.config.getoption("--healing-max-attempts")
    cache_path = (
        None if request.config.getoption("--no-selector-cache")
        else request.config.getoption("--selector-cache-file")
    )
    headless = request.config.getoption("--headless").lower() != "false"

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
            max_heal_attempts=max_heal_attempts,
            cache_path=cache_path,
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
    terminalreporter.write_line(f"  Successful         : {_GLOBAL_REPORT.successful_healings}")
    terminalreporter.write_line(f"  Failed             : {_GLOBAL_REPORT.failed_healings}")
    terminalreporter.write_line(f"  Report             : {report_path}")
    terminalreporter.write_line(f"  Screenshots        : {screenshot_dir}/")
    terminalreporter.write_line("")
    terminalreporter.write_line("  Screenshot naming convention:")
    terminalreporter.write_line("    BEFORE_<selector>_<ts>.png   — broken state")
    terminalreporter.write_line("    AFTER_<selector>_<ts>.png    — healed (element highlighted red)")
    terminalreporter.write_line("    ELEMENT_<selector>_<ts>.png  — tight crop of healed element")
    terminalreporter.write_line("    FAILED_<selector>_<ts>.png   — when healing itself fails")
