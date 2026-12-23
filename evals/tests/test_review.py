"""A run is evidence only if it covers the original cases and explains all failures."""
import json
from types import SimpleNamespace

import pytest

from workflows import check, review


def boundary(*failed):
    all_ids = review.BASELINE["boundary_ids"]
    return {
        "case_count": len(all_ids),
        "passed_count": len(all_ids) - len(failed),
        "isolated_database": True, "production_code_modified": False,
        "cases": [{"id": key, "passed": key not in failed,
                   "diagnostic_only": key in review.BASELINE["boundary_diagnostics"]} for key in all_ids],
    }


def test_new_loss_cannot_be_hidden_by_a_recovery():
    result = review.case_delta(["new", "old"], ["old", "fixed"], observed=["old", "new"])
    assert result == {"new_failures": ["new"], "recovered": ["fixed"],
                      "still_failing": ["old"], "blocking": ["new"]}


def test_known_failures_remain_visible_and_strict_scope_fails(monkeypatch):
    # Reproduce the 2026-12-19 training-only scope, when both cases were still open.
    monkeypatch.setattr(review, "TRACKED_OTHER_TASKS", {"W03", "E01"})
    report = boundary("W03", "E01")
    detail, changes = review.review_report("boundary", report)
    assert "24/26" in detail and changes["boundary"]["blocking"] == []
    assert changes["boundary"]["recovered"] == ["P01"]
    assert changes["boundary"]["still_failing"] == ["E01", "W03"]
    overview = review.summarize([dict(name="boundary", passed=True, changes=changes)])
    assert "W03" in overview["next_step"] and not overview["new_failures"]
    _, strict = review.review_report("boundary", report, strict=True)
    assert strict["boundary"]["blocking"] == ["E01", "W03"]


def test_w03_is_required_even_though_the_frozen_reference_failed_it():
    _, failed = review.review_report("boundary", boundary("W03", "E01"))
    assert failed["boundary"]["blocking"] == ["W03"]
    overview = review.summarize([dict(name="boundary", passed=False, changes=failed)])
    assert "W03" in overview["next_step"]
    _, fixed = review.review_report("boundary", boundary("E01"))
    assert fixed["boundary"]["blocking"] == []
    assert fixed["boundary"]["recovered"] == ["P01", "W03"]
    assert fixed["boundary"]["still_failing"] == ["E01"]
    assert "E01" in review.summarize([dict(name="boundary", passed=True, changes=fixed)])["next_step"]
    _, strict = review.review_report("boundary", boundary("E01"), strict=True)
    assert strict["boundary"]["blocking"] == ["E01"]


@pytest.mark.parametrize("fault", ["missing", "duplicate", "incorrect_total", "changed_id", "unsafe"])
def test_incomplete_or_inconsistent_reports_are_rejected(fault):
    report = boundary("W03", "E01")
    cases = report["cases"]
    if fault == "missing":
        cases.pop()
    elif fault == "duplicate":
        cases[-1]["id"] = cases[0]["id"]
    elif fault == "incorrect_total":
        report["passed_count"] = 26
    elif fault == "changed_id":
        cases[-1]["id"] = "UNKNOWN"
    else:
        report["isolated_database"] = False
    with pytest.raises(ValueError):
        review.review_report("boundary", report)


def test_runner_reads_failures_even_on_process_exit_zero(tmp_path, monkeypatch):
    monkeypatch.setattr(check, "steps", lambda scope, out: [("boundary", ["fake"])])
    monkeypatch.setattr(check.subprocess, "run", lambda *a, **kw: SimpleNamespace(returncode=0))
    (tmp_path / "boundary.json").write_text(json.dumps(boundary("P01", "E01", "W03")), encoding="utf8")
    rows = check.run("plan", tmp_path, tmp_path)
    assert rows[0]["exit_code"] == 0 and not rows[0]["passed"]
    assert "P01" in review.summarize(rows)["next_step"]


def test_live_runner_rejects_a_return_of_e01_in_plan_and_full(tmp_path):
    (tmp_path / "boundary.json").write_text(json.dumps(boundary("E01")), encoding="utf8")
    for scope in ("plan", "full", "evals"):
        _, changes = check.read_result("boundary", tmp_path, tmp_path / "log", scope)
        assert changes["boundary"]["blocking"] == ["E01"]


def test_skipped_python_test_is_not_successful(tmp_path):
    (tmp_path / "pytest.xml").write_text(
        '<testsuite><testcase name="foo"><skipped/></testcase></testsuite>', encoding="utf8")
    _, results = check.read_result("python", tmp_path, None, "quick")
    assert results["pytest"]["blocking"]


@pytest.mark.parametrize("suite", ["javascript", "python"])
def test_new_test_cannot_hide_dropped_original_or_duplicate(suite):
    original = review.ORIGINAL_TESTS[suite]
    names = ([f"{module}.{name}" for module, tests in original.items() for name in tests]
             if suite == "python" else list(original))
    review.require_original_tests(suite, names + ["new"])
    with pytest.raises(ValueError, match="缺少 1 项"):
        review.require_original_tests(suite, names[1:] + ["new"])
    with pytest.raises(ValueError, match="重复 1 项"):
        review.require_original_tests(suite, names + names[:1])


def test_plan_suite_replays_intents_and_boundaries(tmp_path):
    steps = dict(check.steps("plan", tmp_path))
    assert {"python", "intent", "boundary"}.issubset(steps)
    assert "evals/tests/integration/test_nutrition_weight.py" in steps["python"]


def test_source_changes_during_a_run_invalidate_the_result(tmp_path, monkeypatch):
    source = tmp_path / "src/backend/app"
    source.mkdir(parents=True)
    code = source / "example.py"
    code.write_text("first", encoding="utf-8")
    private = tmp_path / "runtime"
    private.mkdir()
    (private / "settings.json").write_text("{}", encoding="utf-8")
    assert list(check.input_hashes(tmp_path)) == ["src/backend/app/example.py"]

    def run(*args):
        code.write_text("second", encoding="utf-8")
        return [{"name": "fake", "passed": True, "changes": {}, "log": "test", "seconds": 0, "detail": "ok"}]

    monkeypatch.setattr(check, "ROOT", tmp_path)
    monkeypatch.setattr(check, "run", run)
    monkeypatch.setattr(check.sys, "argv", ["check.py", "quick"])
    assert check.main() == 1
    summary = next((tmp_path / "evals/runs").glob("*/summary.json"))
    assert json.loads(summary.read_bytes())["review"]["failed_steps"] == ["inputs"]


def test_intent_detects_distinct_primary_and_secondary_regressions():
    cases = [{"id": c["id"], "expected": c["intent"], "predicted": c["intent"],
              "expected_secondary": c.get("secondary_intents", []),
              "predicted_secondary": c.get("secondary_intents", [])}
             for c in review.inputs("intent_eval.json")["cases"]]
    cases[0]["predicted"] = "wrong"
    cases[1]["predicted_secondary"] = ["wrong"]
    report = {"case_count": len(cases), "mode": "offline-rules-and-exact-examples", "cases": cases,
              "primary_accuracy": (len(cases) - 1) / len(cases),
              "secondary_exact_accuracy": (len(cases) - 1) / len(cases)}
    _, changes = review.review_report("intent", report)
    assert cases[0]["id"] in changes["主意图"]["blocking"]
    assert cases[1]["id"] in changes["次意图"]["blocking"]
    assert "eval_qa_08" in changes["主意图"]["recovered"]
    previously_wrong = next(case for case in cases if case["id"] == "eval_adjust_07")
    previously_wrong.update(predicted="wrong", predicted_secondary=[])
    report["primary_accuracy"] -= 1 / len(cases)
    report["secondary_exact_accuracy"] -= 1 / len(cases)
    _, changes = review.review_report("intent", report)
    assert "eval_adjust_07" in changes["主意图"]["blocking"]
    assert "eval_adjust_07" in changes["次意图"]["blocking"]


def test_per_check_failure_cannot_be_hidden_in_a_passing_row():
    cases = [{"id": key, "passed": True, "checks": [{"passed": True}]} for key in review.BASELINE["users"]]
    data = {"provider": "demo", "database_isolated": True, "external_video_live": False, "synthetic_users": len(cases),
            "cases": cases, "case_count": len(cases), "passed_count": len(cases)}
    review.review_report("users", data)
    cases[0]["checks"][0]["passed"] = False
    with pytest.raises(ValueError, match="逐项检查"):
        review.review_report("users", data)


def test_rank_is_rebuilt_from_retrieved_ids():
    cases = [{**q, "evidence_ids": [q["expected_any_ids"][0] + "::01"],
              "first_relevant_rank": 1, "hit_at_5": True} for q in review.inputs("rag_eval.json")["cases"]]
    data = {"cases": cases, "case_count": len(cases), "k": 5, "mrr_at_5": 1.0, "hit_at_5": 1.0}
    review.review_report("rag", data)
    cases[0]["evidence_ids"] = ["unrelated::01"]
    with pytest.raises(ValueError, match="排名与证据"):
        review.review_report("rag", data)
