import asyncio
from backend.app.evaluation import audit_trace, evaluate_case, BatchRequest


def test_trace_audit_rejects_missing_or_orphaned_spans():
    assert not all(c["passed"] for c in audit_trace({}))
    run = {"trace_meta": {"root_span_id": "root"}, "intent": "sport_qa",
           "trace": [{"span_id": "a", "parent_span_id": "missing", "start_ms": 5, "end_ms": 4}]}
    checks = audit_trace(run)
    assert not next(c for c in checks if c["key"] == "轨迹父节点可定位")["passed"]
    assert not next(c for c in checks if c["key"] == "节点起止时间有效")["passed"]


def test_evaluation_uses_registered_users_selected_sport(tmp_path):
    case = {"id": "badminton-safety", "label": "专项隔离", "profile": {"sport": "badminton"},
            "question": "膝盖疼，不敢走路，帮我安排训练", "intent": "safety", "tools": []}
    row = asyncio.run(evaluate_case(case, tmp_path / "isolated.sqlite3", BatchRequest()))
    assert row["run"]["sport"] == "badminton"
    assert row["passed"], row["checks"]


def test_every_step_must_be_reachable_from_one_root_even_when_a_sibling_succeeds():
    def valid(edges):
        run = {"trace_meta": {"root_span_id": "root"}, "intent": "sport_qa",
               "trace": [{"span_id": child, "parent_span_id": parent, "start_ms": 1, "end_ms": 2}
                         for child, parent in edges]}
        return all(check["passed"] for check in audit_trace(run))

    legitimate = [("tool_call", "tool_select"), ("tool_select", "tools"), ("tools", "root"), ("reply", "root")]
    assert valid(legitimate)
    assert not valid([("a", "b"), ("b", "a")])
    assert not valid(legitimate + [("a", "a")])
    assert not valid(legitimate + [("a", "b"), ("b", "c"), ("c", "a")])
    assert not valid(legitimate + [("root", "tools")])
    assert not valid(legitimate + [("orphan", "missing")])
