"""Checks for the diagnostic set. Its model scores are not release thresholds."""
import asyncio
import csv
from collections import Counter
import json
from types import SimpleNamespace

import pytest

from evals.scripts import evaluate_intents, intent_corpus as corpus
from evals.scripts import evaluate_intent_expansion as xl
from evals.scripts import replay_conversation_matrix as turns


def test_frozen_inputs_keep_related_cases_separate_from_the_old_sets():
    suites, manifest = corpus.load_frozen()
    assert manifest["multi_intent_count"] == 32
    old = corpus.read(corpus.LEGACY)["cases"]
    examples = corpus.read(corpus.EXAMPLES)["examples"]
    core = {r["id"]: r for r in suites["core"]}
    assert len(core) == 1024 and len(old) == 64 and len(examples) == 104
    assert all(len(s) == 1024 for s in suites.values())
    assert len({r["id"] for s in suites.values() for r in s}) == 3072
    for case in suites["quote"]:
        quoted = core[case["quoted_id"]]
        assert quoted["sport"] == case["sport"]
        assert quoted["intent"] != case["intent"]
        assert quoted["text"] in case["text"] and case["text"].endswith(core[case["family"]]["text"])
    for suite in suites.values():
        assert Counter(r["family"] for r in suite) == Counter(core.keys())
        for r in suite:
            assert r["intent"] == core[r["family"]]["intent"]
            assert r.get("secondary_intents") == core[r["family"]].get("secondary_intents")
    assert max(corpus.bigram_audit(suites["core"], old + examples).values()) < 0.5


def test_reject_repeated_numbers_and_accidental_relabelling(tmp_path, monkeypatch):
    rows = corpus.read(corpus.SOURCE)["cases"]
    rows[0]["text"] = "练了 17 分钟！"
    with pytest.raises(ValueError, match="duplicate"):
        corpus.validate(rows, [{"text": "练了21分钟。"}])
    changed = tmp_path / "changed.json"
    changed.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(corpus, "MANIFEST", changed)
    with pytest.raises(ValueError, match="frozen inputs changed"):
        corpus.load_frozen()


def result(case, prediction):
    return {**case, "suite": "core", "review_id": corpus.digest(case["id"])[:16],
            "expected": case["intent"], "expected_secondary": case.get("secondary_intents", []),
            "predicted": prediction, "predicted_secondary": [], "correct": prediction == case["intent"],
            "method": "rules-v2", "stages": [{"layer": "rules", "status": "matched"}], "latency_ms": 1}


def test_compare_preserves_both_losses_and_gains_and_exposes_secondary_failure():
    core = corpus.load_frozen()[0]["core"]
    a, b = [c for c in core if c.get("secondary_intents")][:2]
    current = [result(a, a["intent"]), result(b, "clarify")]
    old = xl.checked([result(a, "clarify"), result(b, b["intent"])], [a, b])
    stats = xl.metrics(current, base=old, previous=old)
    assert stats["correct"] == 1 and stats["multi_joint_correct"] == 0
    assert stats["errors_by_method"] == {"rules-v2": 1}
    assert stats["comparison"] == {"previous_correct": 1, "recovered": [a["id"]], "regressed": [b["id"]]}
    assert stats["paired"] == {"base_correct": 1, "lost": 1, "recovered": 1, "changed_label": 2}


def test_reject_incomplete_or_online_trace():
    cases = corpus.load_frozen()[0]["core"][:2]
    row = result(cases[0], "cancel_draft")
    for invalid in ([row], [row, row]):
        with pytest.raises(ValueError, match="case IDs"):
            xl.checked(invalid, cases)
    with pytest.raises(ValueError, match="unaligned"):
        xl.checked([{**row, "correct": not row["correct"]}], cases[:1])
    for stage in ({"layer": "model", "status": "matched"},
                  {"layer": "semantic", "status": "matched", "mode": "dense"}):
        with pytest.raises(ValueError, match="online"):
            xl.checked([{**row, "stages": [stage]}], cases[:1])


def test_real_cli_flow_with_local_stub_keeps_review_blind_and_detects_tampering(tmp_path, monkeypatch):
    suites, manifest = corpus.load_frozen()
    samples = {s: cases[:2] for s, cases in suites.items()}
    monkeypatch.setattr(xl, "load_frozen", lambda: (samples, manifest))
    calls = []

    async def local(message, profile, allow_remote):
        assert allow_remote is False
        calls.append(message)
        return SimpleNamespace(primary_intent="clarify", secondary_intents=[], method="safe-fallback-v1",
                               confidence=0.35, stages=[{"layer": "fallback", "status": "matched"}])

    monkeypatch.setattr(evaluate_intents, "classify_intent", local)
    path = tmp_path / "results"
    asyncio.run(xl.run(path))
    assert len(calls) == 6
    traces = xl.load_previous(path, samples, manifest)
    assert len(traces["core"]) == 2
    with (path / "待复核.csv").open(encoding="utf-8-sig", newline="") as f:
        review = list(csv.reader(f))[1:]
    assert len(review) == 6
    assert {r[0] for r in review} == {v["review_id"] for group in traces.values() for v in group.values()}
    assert all("xl_" not in r[0] and r[4:] == [""] * 4 for r in review)
    with (path / "评测题库.csv").open(encoding="utf-8-sig", newline="") as f:
        cases = list(csv.reader(f))[1:]
    assert len(cases) == 6 and len({r[1] for r in cases[:3]}) == 1
    with pytest.raises(FileExistsError):
        asyncio.run(xl.run(path))
    parsed = corpus.read(path / "metrics.json")
    parsed["trace_sha256"] = ""
    (path / "metrics.json").write_text(json.dumps(parsed), encoding="utf-8")
    with pytest.raises(ValueError, match="trace mismatch"):
        xl.load_previous(path, samples, manifest)


def test_turns_are_frozen_unique_four_message_conversations():
    spec = corpus.read(turns.MATRIX)
    assert corpus.digest(spec) == "9c9a45cb0daa5b1c8559a94999fb108db63595f5d9eea9dc1e59a73a8eb6a2ea"
    cases = list(turns.scenarios(spec))
    assert len(cases) == len({c["id"] for c in cases}) == len({tuple(c["messages"]) for c in cases}) == 128
    assert all(len(c["messages"]) == 4 for c in cases)
    assert len({(c["kind"], c["outcome"]) for c in cases}) == 8


def test_multi_turn_isolates_users_and_preserves_comparison_fields(tmp_path):
    cases = list(turns.scenarios(corpus.read(turns.MATRIX)))
    rows = []
    with turns.local_only(tmp_path) as (agent, store):
        for case in [cases[0], cases[64], cases[67]]:
            db = store(tmp_path / (case["id"] + ".db"), user_id="synthetic")
            rows.append(asyncio.run(turns.replay(db, agent, case)))
    assert all(not row["failures"] for row in rows)
    assert rows[0]["turns"][-1]["active_minutes"] == 15
    assert rows[1]["turns"][-1]["new_values"] == [[30, 6]]
    assert rows[2]["turns"][-1]["new_values"] == []
    assert all(group["unexpected_write"] == 0 for group in turns.summarize(rows).values())
