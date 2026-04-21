"""
SelfHealingPage: A thin wrapper around Playwright's Page object that
automatically injects healing on every locator call.
"""
from typing import Optional
from playwright.async_api import Page

from .healing_engine import HealingEngine, HealingReport


class SelfHealingPage:
    """
    Wraps a Playwright Page to provide automatic selector healing with screenshots.

    Example:
        page = SelfHealingPage(
            raw_page,
            ollama_url="http://localhost:11434",
            model="qwen2.5-coder:3b",
            screenshot_dir="reports/screenshots",
        )
        await page.goto("https://example.com")
        await page.click("#old-btn", purpose="login button")
    """

    def __init__(
        self,
        page: Page,
        ollama_url: str = "http://localhost:11434",
        model: str = "qwen2.5-coder:3b",
        report: Optional[HealingReport] = None,
        screenshot_dir: Optional[str] = "reports/screenshots",
    ):
        self._page = page
        self.report = report or HealingReport()
        self._engine = HealingEngine(
            page=page,
            ollama_url=ollama_url,
            model=model,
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