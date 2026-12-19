"""Editable synthetic retrieval regression, not an independent benchmark."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from project_paths import CASES
from .retrieval import DATA_PATH, MODE, SPORTS, knowledge_summary, retrieve

DEFAULT_DATASET = CASES / "rag_eval.json"


def validate_dataset(data: dict) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("version"), str) or not data["version"].strip():
        raise ValueError("Dataset must have a nonempty version string")
    if data.get("label_type") != "author_created_synthetic_regression":
        raise ValueError("Dataset must explicitly label synthetic regression provenance")
    cases = data.get("cases")
    if not isinstance(cases, list) or not cases:
        raise ValueError("Dataset cases must be a nonempty list")
    documents = {doc["id"]: doc["sport"] for doc in knowledge_summary()["documents"]}
    seen = set()
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError("Every case must be an object")
        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip() or case_id in seen:
            raise ValueError("Case identifiers must be unique nonempty strings")
        seen.add(case_id)
        if case.get("sport") not in SPORTS or not isinstance(case.get("question"), str) or not case["question"].strip():
            raise ValueError(f"{case_id}: sport and question are required")
        expected = case.get("expected_any_ids")
        if not isinstance(expected, list) or not expected or any(not isinstance(item, str) for item in expected):
            raise ValueError(f"{case_id}: expected_any_ids must contain document IDs")
        if len(expected) != len(set(expected)):
            raise ValueError(f"{case_id}: duplicate expected IDs")
        if any(documents.get(item) != case["sport"] for item in expected):
            raise ValueError(f"{case_id}: expected IDs must exist and match sport")


def score_case(evidence: list[dict], expected_ids: list[str]) -> dict:
    """Rank uses emitted chunks; labels refer to parent card/document IDs."""
    expected = set(expected_ids)
    first_rank = next((rank for rank, item in enumerate(evidence[:5], start=1)
                       if item["id"].split("::", 1)[0] in expected), None)
    return {"hit_at_5": first_rank is not None,
            "first_relevant_rank": first_rank,
            "reciprocal_rank_at_5": round(1 / first_rank, 6) if first_rank else 0.0}


def evaluate(dataset_path: Path = DEFAULT_DATASET) -> dict:
    dataset_bytes = Path(dataset_path).read_bytes()
    data = json.loads(dataset_bytes.decode("utf-8"))
    validate_dataset(data)
    cases = []
    for case in data["cases"]:
        result = retrieve(case["question"], case["sport"], top_k=5)
        cases.append({**case, **score_case(result["evidence"], case["expected_any_ids"]),
                      "evidence_ids": [item["id"] for item in result["evidence"]],
                      "evidence_scores": [item["score"] for item in result["evidence"]],
                      "mode": result["mode"]})
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "dataset_version": data["version"],
        "dataset_sha256": hashlib.sha256(dataset_bytes).hexdigest(),
        "corpus_sha256": hashlib.sha256(DATA_PATH.read_bytes()).hexdigest(),
        "label_type": data["label_type"],
        "disclaimer": data.get("description", "Author-created synthetic regression labels, not expert gold."),
        "mode": MODE,
        "k": 5,
        "case_count": len(cases),
        "hit_at_5": round(sum(item["hit_at_5"] for item in cases) / len(cases), 6),
        "mrr_at_5": round(sum(item["reciprocal_rank_at_5"] for item in cases) / len(cases), 6),
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--output", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    try:
        report = evaluate(args.dataset)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    summary = {key: report[key] for key in ("dataset_version", "label_type", "case_count", "hit_at_5", "mrr_at_5", "mode")}
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
