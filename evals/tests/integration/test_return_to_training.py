"""A coaching goal can span a lesson, a new request and several short replies."""
import asyncio
import pytest

from backend.app.agent import run_chat
from backend.app.store import Store
from backend.app.coaching_workflow import prepare_workflow
from backend.app.understanding import understand_request


@pytest.fixture()
def store(tmp_path):
    return Store(tmp_path / "training.sqlite3", user_id="returning")


def ask(store, message, mode="rag"):
    return asyncio.run(run_chat(store, message, "demo", knowledge_mode=mode, live_external=False))


def test_return_after_break_keeps_skill_and_only_asks_open_questions(store):
    original = store.profile()
    lesson = ask(store, "想学卧推，怎么做？")
    assert lesson["intent"] == "sport_qa"
    start = ask(store, "有两个月没去健身了，以前推过52.5kg，给我制定个复健计划")
    assert start["request_understanding"]["source"] == "previous_turn"
    assert start["workflow"]["missing"] == ["equipment", "injury_status"]
    assert "卧推" in start["answer"]
    assert "52.5kg" in start["answer"] and "历史" in start["answer"]
    reply = ask(store, "当前目标，逐步恢复。\n别的暂时没有什么要补充的")
    assert reply["intent"] == "plan_create"
    w = reply["workflow"]
    assert w["resumed"] and w["missing"] == ["equipment", "injury_status"]
    assert "逐步恢复" in w["collected"]["goal"] and "卧推" in w["collected"]["goal"]
    assert w["collected"].get("weight_kg") == original.get("weight_kg")
    assert "目标" not in "".join(w["questions"])
    assert not reply.get("draft_plan")
    gear = ask(store, "在家，只有徒手，今天只练18分钟")
    assert gear["workflow"]["missing"] == ["injury_status"]
    assert not gear["draft_plan"]
    ready = ask(store, "无伤痛")
    assert ready["workflow"]["status"] == "ready"
    assert ready["workflow"]["collected"]["available_minutes"] == 18
    assert ready["workflow"]["collected"]["days_per_week"] == original["days_per_week"]
    assert "卧推" in ready["workflow"]["effective_message"]
    assert "52.5" not in str(ready["draft_plan"])
    assert sum(b["minutes"] for b in ready["draft_plan"]["blocks"]) == 18
    assert "恢复" in str(ready["draft_plan"])
    assert store.profile() == original and not store.active_plan() and not store.sessions()


@pytest.mark.parametrize("phrase", ["当前目标, 慢慢回来", "目标：恢复力量", "我的目标是逐步恢复", "慢慢恢复", "逐步恢复。"])
def test_goal_can_fill_an_existing_question_without_new_request(store, phrase):
    ask(store, "给我制定一个训练计划")
    response = ask(store, phrase)
    assert response["workflow"]["missing"] == ["equipment", "injury_status"]
    assert response["workflow"]["collected"]["goal"].strip(" ：，,。") in phrase
    assert "请先告诉我你想" not in response["answer"]


def test_no_extra_info_is_not_medical_clearance(store):
    ask(store, "帮我制定训练计划，目标增强体能，只有哑铃")
    reply = ask(store, "其他的没有啥需要补充的")
    assert reply["workflow"]["missing"] == ["injury_status"]
    assert not reply["draft_plan"]
    assert ask(store, "取消本次计划")["intent"] == "cancel_draft"
    assert not ask(store, "逐步恢复")["workflow"]


@pytest.mark.parametrize("risk", ["肩膀还在痛", "术后医生要求避免负重", "刚受伤了"])
def test_recovery_cannot_override_safety(store, risk):
    ask(store, "卧推怎么做？")
    resp = ask(store, f"停练一个月，{risk}，在家徒手，帮我制定复健计划")
    assert resp["intent"] == "safety" and not resp.get("draft_plan")


def test_dont_reuse_topic_after_refusal_change_or_mode_switch(store):
    p = understand_request("怎么练卧推", "fitness")
    for message in ["不练卧推了，停练后给我安排恢复训练", "给我制定一个增肌计划", "帮我做复健计划，改练深蹲"]:
        assert understand_request(message, "fitness", p)["topic"] != "卧推"
    ask(store, "卧推怎么做？")
    r = ask(store, "停练三月，给我制定复健计划", "wiki")
    assert "卧推" not in str(r["workflow"])
    assert "恢复" in r["workflow"]["collected"]["goal"]


def test_no_goal_inferred_from_unrelated_negative_or_ambiguous_input(store):
    for msg in ("目标，不知道", "目标是，", "其他都没有", "暂时不想恢复训练"):
        w = prepare_workflow(store, msg, "plan_create", None, store.profile())
        assert "goal" in w["missing"]


def test_past_equipment_is_not_available_by_default(store):
    state = prepare_workflow(store, "过去杠铃卧推过47kg，停练后给我安排复健计划",
                             "plan_create", None, store.profile())
    assert state["missing"] == ["equipment", "injury_status"]
    assert "卧推" in state["collected"]["goal"]
    assert understand_request("健身房，有杠铃和卧推凳", "fitness")["topic"] is None


@pytest.mark.parametrize("answer,items", [
    ("健身房，有杠铃和卧推凳", {"杠铃", "卧推凳"}),
    ("训练地点：健身房，只有哑铃", {"哑铃"}),
    ("有哑铃，在健身房", {"哑铃"}),
    ("在健身房，只有徒手", set()),
])
def test_gym_does_not_swallow_equipment(answer, items):
    from backend.app.plan_limits import equipment_set, update_equipment
    gear = update_equipment(answer, "").value
    assert "健身房" in gear and equipment_set(gear) == items
    if not items:
        assert "徒手" in gear
