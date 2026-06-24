"""
SelfHealingPage: A thin wrapper around Playwright's Page object that
automatically injects healing on every locator call.

Selector-based interactions are wrapped so a broken selector is healed
before the action runs. Everything else (goto, keyboard, mouse, title,
screenshot, ...) is delegated to the underlying Page via ``__getattr__``,
so the wrapper stays a true drop-in for Playwright's Page.
"""
from typing import Optional
from playwright.async_api import Page, Locator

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
        await page.goto("https://example.com")          # delegated to raw Page
        await page.click("#old-btn", purpose="login button")  # healing-aware
    """

    def __init__(
        self,
        page: Page,
        llm: LLMProvider,
        report: Optional[HealingReport] = None,
        screenshot_dir: Optional[str] = "reports/screenshots",
        max_heal_attempts: int = 2,
        cache_path: Optional[str] = None,
    ):
        self._page = page
        self.report = report or HealingReport()
        self._engine = HealingEngine(
            page=page,
            llm=llm,
            report=self.report,
            screenshot_dir=screenshot_dir,
            max_heal_attempts=max_heal_attempts,
            cache_path=cache_path,
        )

    # ── Properties ──────────────────────────────────────────────────────────

    @property
    def url(self) -> str:
        return self._page.url

    @property
    def raw(self) -> Page:
        """Access the underlying Playwright Page directly."""
        return self._page

    # ── Healing-aware actions ───────────────────────────────────────────────
    # Each takes an extra `purpose` describing the element, used by the LLM
    # to disambiguate when the original selector no longer resolves.

    async def click(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"clickable element matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.click(**kwargs)

    async def dblclick(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element to double-click matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.dblclick(**kwargs)

    async def hover(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element to hover matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.hover(**kwargs)

    async def fill(self, selector: str, value: str, purpose: str = "", **kwargs):
        purpose = purpose or f"input field matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.fill(value, **kwargs)

    async def type(self, selector: str, text: str, purpose: str = "", **kwargs):
        purpose = purpose or f"input field to type into matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.type(text, **kwargs)

    async def press(self, selector: str, key: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element to press '{key}' on matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.press(key, **kwargs)

    async def check(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"checkbox/radio to check matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.check(**kwargs)

    async def uncheck(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"checkbox to uncheck matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.uncheck(**kwargs)

    async def select_option(self, selector: str, value=None, purpose: str = "", **kwargs):
        purpose = purpose or f"select dropdown matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.select_option(value, **kwargs)

    async def focus(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element to focus matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.focus(**kwargs)

    async def tap(self, selector: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element to tap matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.tap(**kwargs)

    async def set_input_files(self, selector: str, files, purpose: str = "", **kwargs):
        purpose = purpose or f"file input matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        await locator.set_input_files(files, **kwargs)

    async def text_content(self, selector: str, purpose: str = "", **kwargs) -> str:
        purpose = purpose or f"element with text content matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.text_content(**kwargs)

    async def inner_text(self, selector: str, purpose: str = "", **kwargs) -> str:
        purpose = purpose or f"element with inner text matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.inner_text(**kwargs)

    async def input_value(self, selector: str, purpose: str = "", **kwargs) -> str:
        purpose = purpose or f"input whose value to read matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.input_value(**kwargs)

    async def get_attribute(self, selector: str, name: str, purpose: str = "", **kwargs):
        purpose = purpose or f"element with attribute '{name}' matching '{selector}'"
        locator = await self._engine.find(selector, purpose)
        return await locator.get_attribute(name, **kwargs)

    async def is_visible(self, selector: str, purpose: str = "") -> bool:
        purpose = purpose or f"visible element matching '{selector}'"
        try:
            locator = await self._engine.find(selector, purpose)
            return await locator.is_visible()
        except RuntimeError:
            return False

    async def is_enabled(self, selector: str, purpose: str = "") -> bool:
        purpose = purpose or f"enabled element matching '{selector}'"
        try:
            locator = await self._engine.find(selector, purpose)
            return await locator.is_enabled()
        except RuntimeError:
            return False

    async def wait_for_selector(self, selector: str, purpose: str = "", **kwargs) -> Locator:
        purpose = purpose or f"element matching '{selector}'"
        return await self._engine.find(selector, purpose)

    async def drag_and_drop(
        self,
        source: str,
        target: str,
        source_purpose: str = "",
        target_purpose: str = "",
        **kwargs,
    ):
        """Heal both the drag source and the drop target before dragging."""
        src = await self._engine.find(
            source, source_purpose or f"drag source matching '{source}'"
        )
        tgt = await self._engine.find(
            target, target_purpose or f"drop target matching '{target}'"
        )
        await src.drag_to(tgt, **kwargs)

    # ── Everything else → underlying Page ───────────────────────────────────

    def __getattr__(self, name: str):
        """
        Delegate any attribute not defined on the wrapper to the raw Page.

        This only runs when normal lookup fails, so the healing-aware methods
        and real instance attributes above always take precedence. It makes
        non-selector Page APIs (goto, keyboard, mouse, title, screenshot,
        wait_for_load_state, context, ...) available without hand-listing them.
        """
        # Guard against recursion before _page is set (e.g. during unpickling).
        page = self.__dict__.get("_page")
        if page is None:
            raise AttributeError(name)
        return getattr(page, name)
