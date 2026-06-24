"""
Self-Healing Engine: Intercepts Playwright TimeoutErrors and uses
a local Ollama LLM to suggest replacement selectors from the DOM snapshot.

Screenshot behaviour:
  BEFORE_<selector>_<ts>.png  — full-page shot at the moment the selector breaks
  AFTER_<selector>_<ts>.png   — full-page shot after healing succeeds (element highlighted)
  ELEMENT_<selector>_<ts>.png — tight crop of just the healed element
  FAILED_<selector>_<ts>.png  — full-page shot when healing itself fails
"""
import json
import re
import time
import logging
from pathlib import Path
from typing import Optional, Protocol, runtime_checkable
from dataclasses import dataclass, field, asdict
from datetime import datetime

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)


# ── Data classes ──────────────────────────────────────────────────────────────

@dataclass
class HealingAttempt:
    original_selector: str
    element_purpose: str
    suggested_selector: str
    success: bool
    timestamp: str = field(default_factory=lambda: datetime.utcnow().isoformat())
    model_response_time_ms: float = 0.0
    dom_size_chars: int = 0
    screenshot_before: str = ""    # full-page shot when selector broke
    screenshot_after: str = ""     # full-page shot after healing (element highlighted)
    screenshot_element: str = ""   # tight crop of the healed element only
    provider: str = "ollama"


@dataclass
class HealingReport:
    total_healings_attempted: int = 0
    successful_healings: int = 0
    failed_healings: int = 0
    attempts: list = field(default_factory=list)

    def record(self, attempt: HealingAttempt):
        self.attempts.append(asdict(attempt))
        self.total_healings_attempted += 1
        if attempt.success:
            self.successful_healings += 1
        else:
            self.failed_healings += 1

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)


# ── LLM provider protocol ─────────────────────────────────────────────────────────────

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


OllamaClient = OllamaProvider  # backwards-compat alias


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


# ── DOM helpers ───────────────────────────────────────────────────────────────

def _compress_dom(html: str, max_chars: int = 8000) -> str:
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "svg", "noscript", "head"]):
        tag.decompose()
    KEEP_ATTRS = {"id", "class", "name", "type", "placeholder",
                  "aria-label", "data-testid", "href", "role", "value"}
    for tag in soup.find_all(True):
        for attr in [a for a in tag.attrs if a not in KEEP_ATTRS]:
            del tag[attr]
    compressed = str(soup)
    if len(compressed) > max_chars:
        compressed = compressed[:max_chars] + "\n<!-- DOM truncated -->"
    return compressed


def _build_prompt(
    element_purpose: str,
    original_selector: str,
    dom_snapshot: str,
    failed_selectors: Optional[list] = None,
) -> str:
    retry_note = ""
    if failed_selectors:
        joined = ", ".join(f'"{s}"' for s in failed_selectors)
        retry_note = (
            f"\nIMPORTANT: You previously suggested {joined}, which did NOT match "
            f"any element in this DOM. Do not repeat them — suggest a DIFFERENT selector.\n"
        )

    return f"""You are an expert frontend engineer specializing in test automation.

A Playwright test failed because the CSS selector "{original_selector}" no longer exists in the DOM.
The element's purpose is: "{element_purpose}"
{retry_note}
Analyze the following DOM snapshot and find the BEST selector for this element.

DOM SNAPSHOT:
{dom_snapshot}

Rules:
1. Prefer data-testid, aria-label, id, or name attributes (most stable).
2. Fall back to semantic CSS selectors only if needed.
3. Do NOT use positional selectors like :nth-child unless absolutely necessary.
4. Return ONLY a JSON object with this exact shape — no explanation, no markdown:
{{"selector": "YOUR_SELECTOR_HERE", "confidence": "high|medium|low", "reasoning": "one sentence"}}
"""


def _extract_json(raw: str) -> Optional[dict]:
    match = re.search(r'\{[^{}]+\}', raw, re.DOTALL)
    if match:
        try:
            return json.loads(match.group())
        except json.JSONDecodeError:
            pass
    return None


def _safe_label(selector: str, max_len: int = 40) -> str:
    return re.sub(r"[^a-zA-Z0-9_-]", "_", selector)[:max_len]


# ── Healing engine ────────────────────────────────────────────────────────────

class HealingEngine:
    """
    Drop-in healing layer for Playwright.

    On a selector failure it:
      1. Takes a BEFORE screenshot (broken state)
      2. Compresses the DOM and asks the LLM for a replacement selector
      3. Validates the suggestion in Playwright
      4. Highlights the found element with a red outline
      5. Takes an AFTER full-page screenshot + a tight element crop
      6. Caches the result so the same selector is not re-healed
    """

    def __init__(
        self,
        page,
        llm: LLMProvider,
        report: Optional[HealingReport] = None,
        screenshot_dir: Optional[str] = "reports/screenshots",
        max_heal_attempts: int = 2,
        cache_path: Optional[str] = None,
    ):
        self.page = page
        self.llm = llm
        self.report = report or HealingReport()
        # Cache is keyed by (page_url, original_selector) so the same selector
        # on two different pages never collides.
        self._cache: dict[tuple, str] = {}
        self.max_heal_attempts = max(1, max_heal_attempts)
        self.screenshot_dir = Path(screenshot_dir) if screenshot_dir else None
        if self.screenshot_dir:
            self.screenshot_dir.mkdir(parents=True, exist_ok=True)
        # When cache_path is set, the selector map survives across runs.
        self.cache_path = Path(cache_path) if cache_path else None
        self._load_cache()

    # ── Persistent selector cache ───────────────────────────────────────────

    def _current_url(self) -> str:
        try:
            return self.page.url or ""
        except Exception:
            return ""

    def _load_cache(self) -> None:
        """Load {url: {selector: healed}} from disk into the in-memory map."""
        if not self.cache_path or not self.cache_path.exists():
            return
        try:
            data = json.loads(self.cache_path.read_text())
            for url, mapping in data.items():
                for selector, healed in mapping.items():
                    self._cache[(url, selector)] = healed
            logger.info(f"📂 Loaded {len(self._cache)} cached selector(s) from {self.cache_path}")
        except Exception:
            logger.warning(f"Could not read selector cache at {self.cache_path}; starting fresh.")

    def _save_cache(self) -> None:
        """Persist the in-memory map back to disk as nested {url: {selector: healed}}."""
        if not self.cache_path:
            return
        nested: dict[str, dict] = {}
        for (url, selector), healed in self._cache.items():
            nested.setdefault(str(url), {})[selector] = healed
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(nested, indent=2))
        except Exception:
            logger.warning(f"Could not write selector cache to {self.cache_path}.")

    # ── Screenshot helpers ────────────────────────────────────────────────────

    async def _screenshot_fullpage(self, label: str) -> str:
        if not self.screenshot_dir:
            return ""
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        path = self.screenshot_dir / f"{label}_{ts}.png"
        await self.page.screenshot(path=str(path), full_page=True)
        logger.info(f"📸 Screenshot saved: {path.name}")
        return str(path)

    async def _screenshot_element(self, locator, label: str) -> str:
        if not self.screenshot_dir:
            return ""
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S_%f")
        path = self.screenshot_dir / f"{label}_{ts}.png"
        try:
            await locator.screenshot(path=str(path))
            logger.info(f"📸 Element crop saved: {path.name}")
        except Exception:
            await self.page.screenshot(path=str(path), full_page=True)
            logger.info(f"📸 Fallback full-page saved: {path.name}")
        return str(path)

    async def _highlight_element(self, locator) -> None:
        """Draw a red outline around the healed element for visual debugging."""
        try:
            await locator.evaluate(
                """el => {
                    el.style.outline = '3px solid red';
                    el.style.outlineOffset = '2px';
                    el.style.backgroundColor = 'rgba(255, 0, 0, 0.08)';
                }"""
            )
        except Exception:
            pass

    async def _remove_highlight(self, locator) -> None:
        try:
            await locator.evaluate(
                """el => {
                    el.style.outline = '';
                    el.style.outlineOffset = '';
                    el.style.backgroundColor = '';
                }"""
            )
        except Exception:
            pass

    # ── Core find / heal ──────────────────────────────────────────────────────

    async def find(self, selector: str, purpose: str, timeout: int = 5000):
        cache_key = (self._current_url(), selector)
        if cache_key in self._cache:
            healed = self._cache[cache_key]
            logger.info(f"🔄 Cache hit: '{selector}' -> '{healed}'")
            return self.page.locator(healed)

        try:
            locator = self.page.locator(selector)
            await locator.wait_for(state="attached", timeout=timeout)
            return locator
        except Exception:
            logger.warning(f"⚠️  Selector failed: '{selector}' — initiating healing for: {purpose}")
            return await self._heal(selector, purpose, timeout)

    async def _heal(self, original_selector: str, purpose: str, timeout: int):
        label = _safe_label(original_selector)

        # 1. BEFORE — capture the broken state
        screenshot_before = await self._screenshot_fullpage(f"BEFORE_{label}")

        # 2. Compress the DOM once; it doesn't change between retries
        dom_html = await self.page.content()
        compressed_dom = _compress_dom(dom_html)

        # 3. Query the LLM, retrying with feedback if a suggestion doesn't validate
        success = False
        suggested_selector = None
        confidence = "unknown"
        reasoning = ""
        screenshot_after = ""
        screenshot_element = ""
        failed_selectors: list = []
        total_elapsed_ms = 0.0

        for attempt_num in range(1, self.max_heal_attempts + 1):
            prompt = _build_prompt(
                purpose, original_selector, compressed_dom,
                failed_selectors=failed_selectors,
            )
            logger.info(f"🤖 Querying {self.llm.name} (attempt {attempt_num}/{self.max_heal_attempts})...")
            raw_response, elapsed_ms = self.llm.ask(prompt)
            total_elapsed_ms += elapsed_ms

            parsed = _extract_json(raw_response)
            suggested_selector = parsed.get("selector") if parsed else None
            confidence = parsed.get("confidence", "unknown") if parsed else "unknown"
            reasoning = parsed.get("reasoning", "") if parsed else ""

            if not suggested_selector:
                logger.warning(f"⚠️  Attempt {attempt_num}: no selector parsed from response.")
                continue

            if suggested_selector in failed_selectors:
                # Model repeated a known-bad selector; no point validating again.
                logger.warning(f"⚠️  Attempt {attempt_num}: repeated failed selector '{suggested_selector}'.")
                continue

            try:
                locator = self.page.locator(suggested_selector)
                await locator.wait_for(state="attached", timeout=timeout)
                success = True
                self._cache[(self._current_url(), original_selector)] = suggested_selector
                self._save_cache()

                logger.info(
                    f"✅ Healed! '{original_selector}' -> '{suggested_selector}' "
                    f"[{confidence} confidence, attempt {attempt_num}] — {reasoning}"
                )

                # Highlight → full-page AFTER → element crop → remove highlight
                await self._highlight_element(locator)
                screenshot_after = await self._screenshot_fullpage(f"AFTER_{label}")
                screenshot_element = await self._screenshot_element(locator, f"ELEMENT_{label}")
                await self._remove_highlight(locator)
                break

            except Exception:
                logger.error(
                    f"❌ Attempt {attempt_num}: suggested selector '{suggested_selector}' "
                    f"did not match. Retrying with feedback." if attempt_num < self.max_heal_attempts
                    else f"❌ Suggested selector '{suggested_selector}' also failed."
                )
                failed_selectors.append(suggested_selector)

        if not success:
            screenshot_after = await self._screenshot_fullpage(f"FAILED_{label}")

        attempt = HealingAttempt(
            original_selector=original_selector,
            element_purpose=purpose,
            suggested_selector=suggested_selector or "NONE",
            success=success,
            model_response_time_ms=round(total_elapsed_ms, 2),
            dom_size_chars=len(compressed_dom),
            screenshot_before=screenshot_before,
            screenshot_after=screenshot_after,
            screenshot_element=screenshot_element,
            provider=self.llm.name,
        )
        self.report.record(attempt)

        if success:
            return self.page.locator(suggested_selector)

        tried = ", ".join(f"'{s}'" for s in failed_selectors) or "none valid"
        raise RuntimeError(
            f"Self-healing failed for '{original_selector}' (purpose: {purpose}) "
            f"after {self.max_heal_attempts} attempt(s). Tried: {tried}."
        )