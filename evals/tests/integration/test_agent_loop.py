import asyncio
import time
from types import SimpleNamespace

import pytest

from backend.app import function_tools, providers


def execute(monkeypatch, selector, actions=None, store=None):
    monkeypatch.setattr(providers, "select_bailian_tools", selector)
    steps = []
    results = asyncio.run(function_tools.execute_tools(actions or ["plan"], message="制定训练计划", sport="fitness",
        profile={"available_minutes": 30, "has_partner": False, "has_court": False, "equipment": "徒手"},
        provider="bailian", store=store, live_external=False, trace_steps=steps, parent="test-root"))
    return results, steps


def test_loop_observes_and_finishes(monkeypatch):
    async def select(message, sport, schemas, observations=None):
        if observations:
            assert observations[0]["name"] == "prepare_training_plan"
            assert observations[0]["result"]["available_minutes"] == 30
            return [], []
        return [{"name": "prepare_training_plan", "arguments": {}}], []
    results, steps = execute(monkeypatch, select)
    assert len(results) == 1
    assert steps[-1]["output"]["reason"] == "model_finished"
    assert sum(s["node"] == "loop_decision" for s in steps) == 2


def test_loop_breaks_repeats_and_rejects_unauthorized(monkeypatch):
    async def repeat(*args):
        return [{"name": "prepare_training_plan", "arguments": {}}], []
    results, steps = execute(monkeypatch, repeat)
    assert len(results) == 1
    assert steps[-1]["output"]["reason"] == "repeated_or_unauthorized"
    async def unauthorized(*args):
        return [{"name": "delete_all_users", "arguments": {}}], []
    results, steps = execute(monkeypatch, unauthorized)
    assert results == []
    assert steps[-1]["output"]["calls"] == 0


def test_loop_invalid_arguments_and_unavailable_are_disclosed(monkeypatch):
    async def invalid(*args):
        return [{"name": "prepare_training_plan", "arguments": {"user_id": "other"}}], []
    results, steps = execute(monkeypatch, invalid)
    assert not results and steps[-1]["output"]["reason"] == "invalid_arguments"
    async def unavailable(*args):
        raise providers.BailianError("unavailable")
    results, steps = execute(monkeypatch, unavailable)
    assert results and steps[-1]["output"]["reason"] == "decision_unavailable"
    assert any(s["status"] == "warning" for s in steps)


def test_different_meals_are_not_misclassified_as_repeated_calls(monkeypatch):
    async def select(message, sport, definitions, observations=None):
        if observations:
            return [], []
        return [{"name": "suggest_training_meal", "arguments": {"meal": meal}} for meal in ("breakfast", "lunch", "dinner")], []
    results, steps = execute(monkeypatch, select, ["meal"])
    assert [r["result"]["meal"] for r in results] == ["breakfast", "lunch", "dinner"]
    assert steps[-1]["output"]["reason"] == "model_finished"


def test_null_arguments_do_not_run_the_tool(monkeypatch):
    async def select(*args):
        return [{"name": "prepare_training_plan", "arguments": None}], []

    results, steps = execute(monkeypatch, select)
    assert results == []
    call = next(step for step in steps if step["node"] == "tool_call")
    assert call["input"]["arguments"] is None and call["status"] == "error"
    assert call["output"]["status"] == "invalid_arguments"


def test_tool_failures_are_isolated_and_stop_the_same_round(monkeypatch):
    executed = []

    async def select(*args):
        return [{"name": "get_training_trend", "arguments": {"days": n}} for n in (1, 2, 3)], []

    async def run(*args):
        executed.append(args[-1]["days"])
        if len(executed) == 1:
            raise TypeError("test-only failure")
        return None

    monkeypatch.setattr(function_tools, "call_local_tool", run)
    results, steps = execute(monkeypatch, select, ["trend"], SimpleNamespace(path="stub", user_id="owner"))
    assert executed == [1, 2]
    assert [item["result"]["error_type"] for item in results] == ["TypeError", "InvalidToolResult"]
    calls = [step for step in steps if step["node"] == "tool_call"]
    assert [step["status"] for step in calls] == ["error", "error"]
    assert steps[-1]["output"] == {
        "reason": "failure_limit", "calls": 2, "failures": 2,
        "limits": {"rounds": 3, "calls": 6, "seconds": 45, "failures": 2},
    }


@pytest.mark.parametrize("error", [asyncio.TimeoutError, TimeoutError])
def test_tool_timeout_keeps_prior_results_and_records_the_failed_call(monkeypatch, error):
    async def select(*args):
        return [{"name": "get_training_trend", "arguments": {"days": n}} for n in (1, 2)], []

    async def run(*args):
        if args[-1]["days"] == 2:
            raise error
        return {"status": "ok", "points": [1]}

    monkeypatch.setattr(function_tools, "call_local_tool", run)
    results, steps = execute(monkeypatch, select, ["trend"], SimpleNamespace(path="stub", user_id="owner"))
    assert len(results) == 1 and results[0]["result"]["points"] == [1]
    timeout = [step for step in steps if step["node"] == "tool_call"][-1]
    assert timeout["input"]["arguments"]["days"] == 2
    assert timeout["status"] == "error" and timeout["output"]["error_type"] == "TimeoutError"
    assert steps[-1]["output"]["reason"] == "tool_timeout"


def test_tool_cancellation_propagates_after_tracing(monkeypatch):
    async def select(*args):
        return [{"name": "get_training_trend", "arguments": {"days": 2}}], []

    async def run(*args):
        raise asyncio.CancelledError

    monkeypatch.setattr(function_tools, "call_local_tool", run)
    with pytest.raises(asyncio.CancelledError):
        execute(monkeypatch, select, ["trend"], SimpleNamespace(path="stub", user_id="owner"))


def test_local_fallback_shares_the_remaining_deadline_and_call_count(monkeypatch):
    clock = [0]
    executed = []
    monkeypatch.setattr(function_tools, "time", SimpleNamespace(monotonic=lambda: clock[0], perf_counter=time.perf_counter))

    async def select(*args):
        clock[0] = 44
        raise providers.BailianError("test-only decision outage")

    async def run(*args):
        executed.append(True)
        clock[0] = 46
        return {"status": "ok"}

    monkeypatch.setattr(function_tools, "call_local_tool", run)
    results, steps = execute(monkeypatch, select, ["trend", "plan"], SimpleNamespace(path="stub", user_id="owner"))
    assert results == [] and executed == [True]
    assert steps[-1]["output"]["reason"] == "tool_timeout"
    assert steps[-1]["output"]["calls"] == 1

    async def expired(*args):
        clock[0] = 46
        raise asyncio.TimeoutError

    clock[0] = 0
    results, steps = execute(monkeypatch, expired, ["trend"], SimpleNamespace(path="stub", user_id="owner"))
    assert results == [] and executed == [True]
    assert steps[-1]["output"]["reason"] == "deadline"
    assert steps[-1]["output"]["calls"] == 0
