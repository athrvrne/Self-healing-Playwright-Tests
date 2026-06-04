"""
pytest integration for the evalset.

Parametrizes every case in selector_evalset.json as a separate pytest test.
Lets you run the evalset with the existing --ollama-* / --llm-provider flags
and get per-case pass/fail in the normal pytest output.

Run:
    PYTHONPATH=src pytest src/tests/test_evalset.py -v
    PYTHONPATH=src pytest src/tests/test_evalset.py -v -k "login"
    PYTHONPATH=src pytest src/tests/test_evalset.py -v -k "hard"
"""
import json
from pathlib import Path

import pytest

from pytest_self_healer.healing_engine import (
    _compress_dom,
    _build_prompt,
    _extract_json,
    create_provider,
)

EVALSET_PATH = Path(__file__).parent.parent / "evals" / "selector_evalset.json"


def load_cases():
    data = json.loads(EVALSET_PATH.read_text())
    return data["cases"]


def case_id(case):
    return f"{case['category']}/{case['id']}[{case['difficulty']}]"


@pytest.mark.parametrize("case", load_cases(), ids=[case_id(c) for c in load_cases()])
def test_evalset_case(request, case):
    """
    Each evalset case becomes a pytest test.
    Uses the same --llm-provider / --ollama-model / --anthropic-* flags
    as the rest of the suite.
    """
    provider = create_provider(
        provider=request.config.getoption("--llm-provider"),
        ollama_url=request.config.getoption("--ollama-url"),
        ollama_model=request.config.getoption("--ollama-model"),
        anthropic_api_key=request.config.getoption("--anthropic-api-key"),
        anthropic_model=request.config.getoption("--anthropic-model"),
    )

    compressed = _compress_dom(case["html"])
    prompt = _build_prompt(case["purpose"], case["stale_selector"], compressed)
    raw, elapsed_ms = provider.ask(prompt)
    parsed = _extract_json(raw) or {}

    suggested  = parsed.get("selector", "")
    confidence = parsed.get("confidence", "unknown")
    reasoning  = parsed.get("reasoning", "")
    expected   = case["expected_selectors"]

    matched = any(exp == suggested or exp in suggested or suggested in exp for exp in expected)

    print(f"\n  Stale    : {case['stale_selector']}")
    print(f"  Purpose  : {case['purpose']}")
    print(f"  Suggested: {suggested!r}  [{confidence}]  ({round(elapsed_ms)}ms)")
    print(f"  Reasoning: {reasoning}")
    print(f"  Expected : any of {expected}")
    print(f"  Result   : {'PASS' if matched else 'FAIL'}")

    assert matched, (
        f"LLM suggested {suggested!r} but expected one of {expected}\n"
        f"Raw: {raw[:300]}"
    )
