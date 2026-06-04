"""
Evalset runner for the Self-Healing Playwright Framework.

Loads selector_evalset.json, runs each case through the configured LLM,
scores results, and writes a timestamped JSON report to reports/evals/.

Usage:
    # Against local Ollama (default):
    PYTHONPATH=src python src/evals/run_eval.py

    # Against Anthropic Claude:
    PYTHONPATH=src python src/evals/run_eval.py --provider anthropic --anthropic-model claude-haiku-4-5-20251001

    # Filter to one category only:
    PYTHONPATH=src python src/evals/run_eval.py --category login

    # Filter to a specific difficulty:
    PYTHONPATH=src python src/evals/run_eval.py --difficulty hard

    # Compare two models (run twice, diff the reports):
    PYTHONPATH=src python src/evals/run_eval.py --ollama-model qwen2.5-coder:3b
    PYTHONPATH=src python src/evals/run_eval.py --ollama-model llama3
"""
import argparse
import json
import os
import time
from datetime import datetime
from pathlib import Path

from pytest_self_healer.healing_engine import (
    _compress_dom,
    _build_prompt,
    _extract_json,
    create_provider,
)

# ── Paths ──────────────────────────────────────────────────────────────────────
EVALSET_PATH = Path(__file__).parent / "selector_evalset.json"
REPORTS_DIR  = Path(__file__).parent.parent.parent / "reports" / "evals"


# ── Scoring ────────────────────────────────────────────────────────────────────

def selector_matches(suggested: str, expected_list: list[str]) -> bool:
    """
    True if the suggested selector matches any expected selector.
    Handles both exact matches and subset matches
    (e.g. "input[name='username']" matches "[name='username']").
    """
    if not suggested:
        return False
    for exp in expected_list:
        if exp == suggested:
            return True
        if exp in suggested or suggested in exp:
            return True
    return False


# ── Runner ─────────────────────────────────────────────────────────────────────

def run_case(case: dict, provider) -> dict:
    """Run a single eval case and return the result dict."""
    compressed = _compress_dom(case["html"])
    prompt = _build_prompt(case["purpose"], case["stale_selector"], compressed)

    t0 = time.perf_counter()
    raw, elapsed_ms = provider.ask(prompt)
    parsed = _extract_json(raw) or {}

    suggested = parsed.get("selector", "")
    confidence = parsed.get("confidence", "unknown")
    reasoning  = parsed.get("reasoning", "")
    matched    = selector_matches(suggested, case["expected_selectors"])

    return {
        "id":                case["id"],
        "category":          case["category"],
        "difficulty":        case["difficulty"],
        "stale_selector":    case["stale_selector"],
        "purpose":           case["purpose"],
        "suggested":         suggested,
        "confidence":        confidence,
        "reasoning":         reasoning,
        "expected_any_of":   case["expected_selectors"],
        "matched":           matched,
        "elapsed_ms":        round(elapsed_ms, 1),
        "raw_response":      raw[:500],          # truncated for readability
    }


def run_eval(args) -> None:
    # Load evalset
    evalset = json.loads(EVALSET_PATH.read_text())
    cases   = evalset["cases"]

    # Apply filters
    if args.category:
        cases = [c for c in cases if c["category"] == args.category]
    if args.difficulty:
        cases = [c for c in cases if c["difficulty"] == args.difficulty]

    if not cases:
        print("⚠️  No cases matched the given filters.")
        return

    # Build provider
    provider = create_provider(
        provider=args.provider,
        ollama_url=args.ollama_url,
        ollama_model=args.ollama_model,
        anthropic_api_key=args.anthropic_api_key or os.environ.get("ANTHROPIC_API_KEY"),
        anthropic_model=args.anthropic_model,
    )

    print(f"\n{'='*60}")
    print(f"  Eval Runner — Self-Healing Playwright Framework")
    print(f"  Evalset version : {evalset['version']}")
    print(f"  Provider        : {provider.name}")
    print(f"  Cases           : {len(cases)}")
    if args.category:
        print(f"  Category filter : {args.category}")
    if args.difficulty:
        print(f"  Difficulty filter: {args.difficulty}")
    print(f"{'='*60}\n")

    results = []
    for i, case in enumerate(cases, 1):
        print(f"  [{i}/{len(cases)}] {case['id']} ({case['difficulty']})... ", end="", flush=True)
        result = run_case(case, provider)
        results.append(result)
        icon = "✅" if result["matched"] else "❌"
        print(f"{icon}  {result['suggested']!r}  [{result['confidence']}]  ({result['elapsed_ms']}ms)")

    # ── Score by category ──────────────────────────────────────────────────────
    categories = sorted({r["category"] for r in results})
    category_scores = {}
    for cat in categories:
        cat_results = [r for r in results if r["category"] == cat]
        correct = sum(1 for r in cat_results if r["matched"])
        category_scores[cat] = {"correct": correct, "total": len(cat_results)}

    difficulties = ["easy", "medium", "hard"]
    difficulty_scores = {}
    for diff in difficulties:
        diff_results = [r for r in results if r["difficulty"] == diff]
        if diff_results:
            correct = sum(1 for r in diff_results if r["matched"])
            difficulty_scores[diff] = {"correct": correct, "total": len(diff_results)}

    total_correct = sum(1 for r in results if r["matched"])
    total         = len(results)
    accuracy_pct  = round((total_correct / total) * 100, 1) if total else 0

    avg_ms        = round(sum(r["elapsed_ms"] for r in results) / len(results), 1)

    # ── Print summary ──────────────────────────────────────────────────────────
    print(f"\n{'='*60}")
    print(f"  RESULTS")
    print(f"{'='*60}")
    print(f"  Overall accuracy : {total_correct}/{total}  ({accuracy_pct}%)")
    print(f"  Avg response time: {avg_ms}ms")
    print()

    print("  By category:")
    for cat, s in category_scores.items():
        pct = round(s["correct"] / s["total"] * 100, 1)
        bar = "█" * s["correct"] + "░" * (s["total"] - s["correct"])
        print(f"    {cat:<15} {bar}  {s['correct']}/{s['total']} ({pct}%)")

    print()
    print("  By difficulty:")
    for diff in difficulties:
        if diff in difficulty_scores:
            s   = difficulty_scores[diff]
            pct = round(s["correct"] / s["total"] * 100, 1)
            print(f"    {diff:<10} {s['correct']}/{s['total']} ({pct}%)")

    print()
    print("  Failed cases:")
    failed = [r for r in results if not r["matched"]]
    if failed:
        for r in failed:
            print(f"    ❌ {r['id']}")
            print(f"       Stale   : {r['stale_selector']}")
            print(f"       Got     : {r['suggested']!r}")
            print(f"       Expected: {r['expected_any_of']}")
    else:
        print("    🎉 All cases passed!")

    print(f"{'='*60}\n")

    # ── Write report ───────────────────────────────────────────────────────────
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
    report_path = REPORTS_DIR / f"eval_{provider.name}_{ts}.json"

    report = {
        "timestamp":        datetime.utcnow().isoformat(),
        "evalset_version":  evalset["version"],
        "provider":         provider.name,
        "total_cases":      total,
        "correct":          total_correct,
        "accuracy_pct":     accuracy_pct,
        "avg_response_ms":  avg_ms,
        "category_scores":  category_scores,
        "difficulty_scores": difficulty_scores,
        "results":          results,
    }
    report_path.write_text(json.dumps(report, indent=2))
    print(f"  📄 Report saved: {report_path}\n")


# ── CLI ────────────────────────────────────────────────────────────────────────

def parse_args():
    p = argparse.ArgumentParser(description="Run the selector healing evalset")
    p.add_argument("--provider",          default="ollama",
                   choices=["ollama", "anthropic", "auto"])
    p.add_argument("--ollama-url",        default="http://localhost:11434")
    p.add_argument("--ollama-model",      default="qwen2.5-coder:3b")
    p.add_argument("--anthropic-model",   default="claude-haiku-4-5-20251001")
    p.add_argument("--anthropic-api-key", default=None)
    p.add_argument("--category",          default=None,
                   help="Filter to a single category (e.g. login, checkout, search)")
    p.add_argument("--difficulty",        default=None,
                   choices=["easy", "medium", "hard"],
                   help="Filter to a single difficulty level")
    return p.parse_args()


if __name__ == "__main__":
    run_eval(parse_args())
