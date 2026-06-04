"""
Compare two eval report JSONs side by side.

Usage:
    PYTHONPATH=src python src/evals/compare_models.py \
        reports/evals/eval_ollama_20260601_120000.json \
        reports/evals/eval_anthropic_20260601_120500.json
"""
import json
import sys
from pathlib import Path


def load(path: str) -> dict:
    return json.loads(Path(path).read_text())


def compare(path_a: str, path_b: str) -> None:
    a = load(path_a)
    b = load(path_b)

    name_a = f"{a['provider']} ({Path(path_a).stem})"
    name_b = f"{b['provider']} ({Path(path_b).stem})"

    print(f"\n{'='*65}")
    print(f"  Model Comparison")
    print(f"{'='*65}")
    print(f"  A: {name_a}")
    print(f"  B: {name_b}")
    print()

    def pct(r): return r["accuracy_pct"]
    winner = name_a if pct(a) >= pct(b) else name_b
    print(f"  {'Metric':<25} {'A':>10} {'B':>10}  {'Delta':>8}")
    print(f"  {'-'*55}")
    print(f"  {'Accuracy':<25} {pct(a):>9}% {pct(b):>9}%  {pct(b)-pct(a):>+7.1f}%")
    print(f"  {'Avg response (ms)':<25} {a['avg_response_ms']:>10} {b['avg_response_ms']:>10}  {b['avg_response_ms']-a['avg_response_ms']:>+8.1f}")
    print(f"  {'Total cases':<25} {a['total_cases']:>10} {b['total_cases']:>10}")
    print()

    # Per-category breakdown
    all_cats = sorted(set(list(a["category_scores"]) + list(b["category_scores"])))
    print(f"  {'Category':<20} {'A':>8} {'B':>8}  Winner")
    print(f"  {'-'*50}")
    for cat in all_cats:
        sa = a["category_scores"].get(cat, {})
        sb = b["category_scores"].get(cat, {})
        pct_a = round(sa["correct"] / sa["total"] * 100) if sa else 0
        pct_b = round(sb["correct"] / sb["total"] * 100) if sb else 0
        w = "A" if pct_a > pct_b else ("B" if pct_b > pct_a else "tie")
        print(f"  {cat:<20} {pct_a:>7}% {pct_b:>7}%  {w}")

    print()

    # Per-case diff: cases where they disagree
    results_a = {r["id"]: r for r in a["results"]}
    results_b = {r["id"]: r for r in b["results"]}
    all_ids = sorted(set(list(results_a) + list(results_b)))

    disagreements = [
        cid for cid in all_ids
        if cid in results_a and cid in results_b
        and results_a[cid]["matched"] != results_b[cid]["matched"]
    ]

    if disagreements:
        print(f"  Cases where A and B disagree ({len(disagreements)}):")
        for cid in disagreements:
            ra = results_a.get(cid, {})
            rb = results_b.get(cid, {})
            a_icon = "✅" if ra.get("matched") else "❌"
            b_icon = "✅" if rb.get("matched") else "❌"
            print(f"    {cid}")
            print(f"      A {a_icon}: {ra.get('suggested')!r}")
            print(f"      B {b_icon}: {rb.get('suggested')!r}")
    else:
        print("  No disagreements — both models produced the same pass/fail on all cases.")

    print(f"\n  Overall winner: {winner}")
    print(f"{'='*65}\n")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: compare_models.py <report_a.json> <report_b.json>")
        sys.exit(1)
    compare(sys.argv[1], sys.argv[2])
