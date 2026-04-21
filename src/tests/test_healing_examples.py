"""
Example test suite demonstrating the Self-Healing Framework.

These tests intentionally use STALE selectors that no longer exist,
relying on the LLM to suggest the correct replacements.

Run with:
    pytest tests/ -v --ollama-url=http://localhost:11434 --ollama-model=llama3
"""
import pytest
import pytest_asyncio


# ─────────────────────────────────────────────────────────────────────────────
# Test: Login form
# Scenario: The dev renamed data-testid="login-submit" → data-testid="btn-login"
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_login_flow(healing_page):
    """
    Attempt login using STALE selectors.
    The framework heals them automatically.
    """
    await healing_page.goto("https://the-internet.herokuapp.com/login")
    await healing_page.wait_for_load_state("networkidle")

    # These selectors are intentionally wrong/stale
    await healing_page.fill(
        selector="#user-name",           # stale: was renamed from #user-name
        value="tomsmith",
        purpose="username input field on login form",
    )
    await healing_page.fill(
        selector="#pass",                # stale: correct is #password
        value="SuperSecretPassword!",
        purpose="password input field on login form",
    )
    await healing_page.click(
        selector="button[data-id='login']",   # stale: correct is button[type='submit']
        purpose="login submit button",
    )

    # Verify success banner appeared
    success_text = await healing_page.text_content(
        selector=".flash.success-message",   # stale: correct is #flash
        purpose="success notification message after login",
    )
    assert "You logged into a secure area!" in success_text


# ─────────────────────────────────────────────────────────────────────────────
# Test: Search functionality
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_dynamic_content(healing_page):
    """
    Tests dynamic content loading with stale selectors.
    """
    await healing_page.goto("https://the-internet.herokuapp.com/dynamic_loading/2")
    await healing_page.wait_for_load_state("networkidle")

    await healing_page.click(
        selector="#start > input[type='button']",  # Likely still valid, kept as-is
        purpose="start button to trigger dynamic content loading",
    )

    # Stale: developer moved text to a different container
    content = await healing_page.text_content(
        selector=".loaded-text",   # stale: correct is #finish > h4
        purpose="dynamically loaded text content that appears after clicking start",
    )
    assert "Hello World!" in content


# ─────────────────────────────────────────────────────────────────────────────
# Test: Form inputs
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_form_interaction(healing_page):
    """
    Interacts with a form using mixed valid/invalid selectors.
    """
    await healing_page.goto("https://the-internet.herokuapp.com/forgot_password")
    await healing_page.wait_for_load_state("networkidle")

    # email field — stale selector
    await healing_page.fill(
        selector="input.email-field",     # stale: correct is #email
        value="test@example.com",
        purpose="email input field on forgot password form",
    )

    await healing_page.click(
        selector="button#retrieve",       # stale: correct is button[type='submit']
        purpose="retrieve password submit button",
    )


# ─────────────────────────────────────────────────────────────────────────────
# Test: Healing cache demonstration
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_healing_cache_reuse(healing_page):
    """
    Calls the same stale selector twice to demonstrate LLM result caching.
    The second call should be instant (no LLM round-trip).
    """
    await healing_page.goto("https://the-internet.herokuapp.com/login")
    await healing_page.wait_for_load_state("networkidle")

    # First call — heals and caches
    await healing_page.fill(
        selector="#user-name",
        value="tomsmith",
        purpose="username input field on login form",
    )

    # Second call on same page — uses cache
    await healing_page.fill(
        selector="#user-name",
        value="tomsmith_updated",
        purpose="username input field on login form",
    )
