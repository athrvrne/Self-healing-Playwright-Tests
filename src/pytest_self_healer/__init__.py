"""
pytest-self-healer: Auto-heal broken Playwright selectors using a local or cloud LLM.
"""
from .healing_engine import (
    HealingEngine,
    HealingReport,
    HealingAttempt,
    OllamaProvider,
    AnthropicProvider,
    LLMProvider,
    create_provider,
)
from .page_wrapper import SelfHealingPage

__version__ = "0.1.0"
__all__ = [
    "HealingEngine",
    "HealingReport",
    "HealingAttempt",
    "OllamaProvider",
    "AnthropicProvider",
    "LLMProvider",
    "create_provider",
    "SelfHealingPage",
]
