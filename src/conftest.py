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
from self_healer.healing_engine import HealingReport


# ── CLI options ───────────────────────────────────────────────────────────────

def pytest_addoption(parser):
    parser.addoption("--ollama-url", default="http://localhost:11434")
    parser.addoption("--ollama-model", default="qwen2.5-coder:3b")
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
    ollama_url    = request.config.getoption("--ollama-url")
    model         = request.config.getoption("--ollama-model")
    screenshot_dir = request.config.getoption("--screenshot-dir")
    headless      = request.config.getoption("--headless").lower() != "false"

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=headless)
        context = await browser.new_context()
        raw_page = await context.new_page()

        page = SelfHealingPage(
            page=raw_page,
            ollama_url=ollama_url,
            model=model,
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