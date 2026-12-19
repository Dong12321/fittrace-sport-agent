"""Issue 005. Replay complete local turns and inspect decisions, tools and stored drafts."""
import asyncio
import json

import pytest

from backend.app.agent import run_chat
from backend.app.coaching_workflow import prepare_workflow
from backend.app.store import Store
from project_paths import CASES

SCENARIOS = json.loads((CASES / "005-plan-constraints.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", SCENARIOS, ids=lambda case: case["id"])
def test_plan_conditions_follow_the_current_task(tmp_path, case):
    db = Store(tmp_path / "plan.sqlite3")
    db.select_sport("badminton")
    original = db.save_profile({**db.profile(), "available_minutes": 45, **case["profile"]})

    for i, message in enumerate(case["messages"]):
        run = asyncio.run(run_chat(db, message, "demo", live_external=False))
        if i + 1 < len(case["messages"]):
            assert run["status"] == "waiting_information" and not run["draft_plan"]
        assert db.profile() == original
        assert db.active_plan() is None
        assert not db.sessions()

    expected = case["expected"]
    plan = run["draft_plan"]
    assert plan and plan["status"] == "draft"
    trace = next(s["output"]["constraints"] for s in run["trace"] if s["node"] == "rewrite")
    tool = next(t["result"] for t in run["tool_results"] if t["name"] == "prepare_training_plan")
    for source in (trace, tool, plan["constraints"]):
        assert {k: source[k] for k in expected} == expected
    assert 0 < sum(b["minutes"] for b in plan["blocks"]) <= expected["available_minutes"]
    for block in plan["blocks"]:
        assert expected["has_court"] or not block["requires_court"]
        assert expected["has_partner"] or not block["requires_partner"]
    assert db.confirm(plan["id"], plan["base_version"])["status"] == "active"
    assert db.confirm(plan["id"], plan["base_version"])["version"] == 1
    assert db.profile() == original
    if case["id"] == "D-change-court":
        assert plan["temporary_availability"] == ["has_court"]
        assert "不更改长期档案" in run["answer"]
        next_run = asyncio.run(run_chat(
            db, "帮我制定一个新的羽毛球训练计划，目标是高远球，器材是球拍，无伤痛。",
            "demo", live_external=False,
        ))
        next_plan = next_run["draft_plan"]
        assert not next_plan.get("temporary_availability")
        assert not next_plan["constraints"]["has_court"]
        assert not any(b["requires_court"] for b in next_plan["blocks"])
        assert db.active_plan()["id"] == plan["id"]
        assert db.profile() == original


@pytest.mark.parametrize(("message", "minutes"), [
    ("帮我制定训练计划，本来有30分钟，改成15分钟", 15),
    ("我今天练了20分钟，帮我调整下次计划", 45),
    ("刚练了30分钟，帮我调整下次计划，只有15分钟", 15),
])
def test_time_is_consistent_across_intake_and_draft(tmp_path, message, minutes):
    db = Store(tmp_path / "minutes.sqlite3")
    original = db.save_profile({**db.profile(), "goal": "日常运动", "equipment": "徒手",
                                "injury_status": "无伤痛", "available_minutes": 45})
    run = asyncio.run(run_chat(db, message, "demo", live_external=False))
    assert run["workflow"]["collected"]["available_minutes"] == minutes
    assert run["draft_plan"]["constraints"]["available_minutes"] == minutes
    assert db.profile() == original and db.active_plan() is None
    assert db.sessions() == []


def test_rejecting_a_draft_does_not_create_or_confirm_another(tmp_path):
    db = Store(tmp_path / "decline.sqlite3")
    profile = db.save_profile({**db.profile(), "goal": "日常运动", "equipment": "徒手",
                               "injury_status": "无伤痛"})
    first = asyncio.run(run_chat(db, "帮我制定一个训练计划。", "demo", live_external=False))
    assert first["draft_plan"]["status"] == "draft"
    with db.connection() as connection:
        before = connection.execute("SELECT id,body FROM plans ORDER BY id").fetchall()
    rejected = asyncio.run(run_chat(db, "别采用刚才的安排", "demo", live_external=False))
    assert rejected["intent"] == "cancel_draft" and not rejected["draft_plan"]
    assert not rejected.get("tool_results") and not rejected.get("tool_action")
    with db.connection() as connection:
        assert connection.execute("SELECT id,body FROM plans ORDER BY id").fetchall() == before
    assert db.profile() == profile and db.active_plan() is None and db.sessions() == []


def test_pending_intake_accepts_rejection_but_not_a_help_question(tmp_path):
    db = Store(tmp_path / "pending.sqlite3")
    initial = asyncio.run(run_chat(db, "请制定一个训练计划，只有15分钟。", "demo", live_external=False))
    assert initial["status"] == "waiting_information"
    assert prepare_workflow(db, "怎么取消计划？", "sport_qa", None, db.profile()) is None
    assert prepare_workflow(db, "膝盖痛，取消计划", "safety", None, db.profile()) is None
    declined = asyncio.run(run_chat(db, "不要采用这份安排", "demo", live_external=False))
    assert declined["intent"] == "cancel_draft" and declined["status"] == "cancelled"
    assert not declined["draft_plan"] and not declined.get("tool_results")
    assert db.active_plan() is None and db.sessions() == []


@pytest.mark.parametrize("mode", ["rag", "wiki"])
def test_cancellation_help_is_product_guidance_not_sports_advice(tmp_path, mode):
    db = Store(tmp_path / "help.sqlite3")
    profile = db.select_sport("badminton")
    run = asyncio.run(run_chat(db, "如何取消未确认的草稿？", "demo", knowledge_mode=mode,
                               action="plan" if mode == "wiki" else None, live_external=False))
    assert run["intent"] == "sport_qa" and run["status"] == "completed"
    assert "不点击" in run["answer"] and "采用这份计划" in run["answer"] and "不会" in run["answer"]
    assert not run["evidence"] and not run.get("tool_results") and not run["draft_plan"]
    assert not run.get("workflow") and db.profile() == profile and db.active_plan() is None
    assert db.sessions() == []
