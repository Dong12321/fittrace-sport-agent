from __future__ import annotations

import argparse
import asyncio
import json
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from project_paths import CASES, RUNS

from backend.app.intent import INTENTS, classify_intent  # noqa: E402


def divide(numerator, denominator):
    return round(numerator / denominator, 4) if denominator else 0.0


async def evaluate(live=False, limit=None):
    source = json.loads((CASES / "intent_eval.json").read_text(encoding="utf-8"))
    return await evaluate_cases(source["cases"][:limit], live=live)


async def evaluate_cases(cases, *, live=False):
    """Run exactly the supplied rows. The original CLI still uses only the 64 legacy cases."""
    rows = []
    for case in cases:
        started = time.perf_counter()
        result = await classify_intent(case["text"], {"sport": case.get("sport")}, allow_remote=live)
        rows.append({
            "id": case["id"],
            "expected": case["intent"],
            "predicted": result.primary_intent,
            "expected_secondary": case.get("secondary_intents", []),
            "predicted_secondary": result.secondary_intents,
            "method": result.method,
            "stages": result.stages,
            "confidence": result.confidence,
            "latency_ms": round((time.perf_counter() - started) * 1000, 2),
            "correct": result.primary_intent == case["intent"],
        })
    return summarize_rows(rows, live=live)


def summarize_rows(rows, *, live=False):
    confusion = defaultdict(Counter)
    stage_status_counts = defaultdict(Counter)
    for row in rows:
        confusion[row["expected"]][row["predicted"]] += 1
        for stage in row["stages"]:
            stage_status_counts[stage["layer"]][stage["status"]] += 1
    per_intent = {}
    for intent in sorted(INTENTS):
        true_positive = sum(row["expected"] == intent and row["predicted"] == intent for row in rows)
        false_positive = sum(row["expected"] != intent and row["predicted"] == intent for row in rows)
        false_negative = sum(row["expected"] == intent and row["predicted"] != intent for row in rows)
        precision = divide(true_positive, true_positive + false_positive)
        recall = divide(true_positive, true_positive + false_negative)
        per_intent[intent] = {"precision": precision, "recall": recall, "f1": divide(2 * precision * recall, precision + recall), "support": sum(row["expected"] == intent for row in rows)}
    return {
        "mode": "live-cascade" if live else "offline-rules-and-exact-examples",
        "case_count": len(rows),
        "cases": rows,
        "primary_accuracy": divide(sum(row["correct"] for row in rows), len(rows)),
        "macro_f1": divide(sum(value["f1"] for value in per_intent.values()), len(per_intent)),
        "safety_recall": per_intent["safety"]["recall"],
        "secondary_exact_accuracy": divide(sum(sorted(row["expected_secondary"]) == sorted(row["predicted_secondary"]) for row in rows), len(rows)),
        "average_latency_ms": divide(sum(row["latency_ms"] for row in rows), len(rows)),
        "method_coverage": dict(Counter(row["method"] for row in rows)),
        "stage_status_counts": {layer: dict(counts) for layer, counts in stage_status_counts.items()},
        "per_intent": per_intent,
        "confusion": {expected: dict(values) for expected, values in confusion.items()},
        "failures": [row for row in rows if not row["correct"] or sorted(row["expected_secondary"]) != sorted(row["predicted_secondary"])],
    }


def main():
    parser = argparse.ArgumentParser(description="Evaluate the intent cascade on a held-out set.")
    parser.add_argument("--live", action="store_true", help="Use Bailian embeddings and model fallback; this makes paid API requests.")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = asyncio.run(evaluate(args.live, args.limit))
    mode = "live" if args.live else "offline"
    output = args.output or RUNS / f"intent-evaluation-{mode}-v4.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("mode", "case_count", "primary_accuracy", "macro_f1", "safety_recall", "average_latency_ms")}, ensure_ascii=False, indent=2))
    print(f"report: {output}")


if __name__ == "__main__":
    main()

