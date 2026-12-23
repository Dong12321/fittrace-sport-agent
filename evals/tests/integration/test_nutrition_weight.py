"""W03: an exercise load must never answer the nutrition intake's weight question."""
import asyncio

import pytest

from backend.app import agent
from backend.app.coaching_workflow import prepare_workflow
from backend.app.store import Store


@pytest.fixture
def intake(tmp_path):
    db = Store(tmp_path / "nutrition.sqlite3")
    first = prepare_workflow(db, "制定减脂饮食计划，花生过敏", "sport_qa", None, db.profile())
    db.save_run({"run_id": "nutrition-start", "sport": "fitness", "workflow": first})
    return db


@pytest.mark.parametrize("message", [
    "卧推 60kg，做了3组", "卧推60kg，做了3组", "深蹲 80 公斤", "使用 15kg 哑铃",
    "60kg 卧推", "卧推，60kg，3组", "60kg，做3组", "硬拉 100kg × 5", "杠铃重量 50KG",
    "饮食计划，卧推 60kg，做了3组", "卧推 60kg，身高175cm，30岁",
    "卧推，60kg，身高175cm，30岁", "30岁，60kg，做了3组", "175cm，60kg 3组",
    "80kg，70kg，30岁", "目标体重 60kg", "制定饮食计划我卧推，60kg",
])
def test_load_keeps_intake_open_without_inventing_a_weight(intake, message):
    state = prepare_workflow(intake, message, "sport_qa", None, intake.profile())
    assert state and state["resumed"] and state["kind"] == "nutrition"
    assert state["status"] == "waiting_information" and "weight_kg" in state["missing"]
    assert not state["invalid"] and "花生" in state["collected"]["restrictions"]
    for key in ("collected", "sources", "profile_overlay"):
        assert "weight_kg" not in state[key]
    if "身高" in message:
        assert state["collected"]["height_cm"] == 175 and state["collected"]["age"] == 30


@pytest.mark.parametrize("message, expected", [
    ("我的体重是 60kg", 60), ("体重为72.5公斤，卧推 60kg", 72.5),
    ("卧推 60kg，我体重72kg", 72), ("体重72kg，卧推 60kg", 72),
    ("体重70kg，更正体重72kg，深蹲 80kg", 72),
    ("70 公斤", 70), ("72.5KG。", 72.5), ("175cm，70kg，30岁，每周三天", 70),
    ("175cm 70kg 30岁", 70), ("175cm，70kg，30岁，卧推 60kg", 70),
    ("70kg，清淡，久坐，无忌口", 70), ("饮食计划，70kg", 70),
    ("体重 72kg，目标体重 60kg", 72), ("卧推 60kg，体重是72kg", 72),
    ("175cm，70kg，30岁，卧推，60kg", 70), ("卧推，60kg，175cm，70kg，30岁", 70),
    ("175cm，70kg，卧推 60kg", 70), ("深蹲 80公斤，70kg，30岁", 70),
])
def test_real_body_weight_survives_loads_and_corrections(intake, message, expected):
    state = prepare_workflow(intake, message, "sport_qa", None, intake.profile())
    assert state["collected"]["weight_kg"] == state["profile_overlay"]["weight_kg"] == expected
    assert state["sources"]["weight_kg"] == "user_message" and "weight_kg" not in state["missing"]
    assert intake.profile()["weight_kg"] is None


@pytest.mark.parametrize("load", ["60kg", "15公斤"])
def test_load_neither_replaces_nor_invalidates_saved_weight(tmp_path, load):
    db = Store(tmp_path / "profile.sqlite3")
    profile = db.save_profile({**db.profile(), "weight_kg": 72})
    state = prepare_workflow(db, f"制定饮食计划，我用 {load} 的哑铃", "sport_qa", None, profile)
    assert state["collected"]["weight_kg"] == 72 and state["sources"]["weight_kg"] == "profile"
    assert not state["invalid"] and db.profile() == profile


def test_bad_unit_cannot_fall_back_to_load(intake):
    state = prepare_workflow(intake, "我的体重是140斤，卧推 60kg", "sport_qa", None, intake.profile())
    assert "weight_kg" in state["invalid_fields"] and "weight_kg" in state["missing"]
    assert "weight_kg" not in state["collected"]
    intake.save_run({"run_id": "bad-unit", "sport": "fitness", "workflow": state})
    load = prepare_workflow(intake, "卧推 60kg", "sport_qa", "meal", intake.profile())
    assert load["resumed"] and "weight_kg" in load["invalid_fields"] and "weight_kg" in load["missing"]
    assert prepare_workflow(intake, "卧推 60kg 后推荐晚餐", "sport_qa", "meal", intake.profile()) is None


def test_load_preserves_a_previous_correction_and_does_not_capture_other_requests(intake):
    profile = intake.profile()
    first = prepare_workflow(intake, "更正体重是72公斤", "sport_qa", None, profile)
    intake.save_run({"run_id": "known-weight", "sport": "fitness", "workflow": first})
    second = prepare_workflow(intake, "深蹲 80kg，久坐办公", "sport_qa", None, profile)
    assert second["collected"]["weight_kg"] == 72 and second["collected"]["activity"] == "久坐办公"
    assert second["sources"]["weight_kg"] == "user_message"
    for message, intent in [
        ("卧推 60kg 怎么练？", "sport_qa"), ("卧推 60kg 有进步吗", "progress_review"),
        ("记录一下我卧推 60kg", "training_record"), ("卧推 60kg 肩膀疼", "safety"),
    ]:
        assert prepare_workflow(intake, message, intent, None, profile) is None


def test_wait_for_body_weight_before_calling_meal_tools(tmp_path, monkeypatch):
    db = Store(tmp_path / "chat.sqlite3")
    original = db.profile()
    tool_weights = []
    execute = agent.execute_tools

    async def capture(*args, **kwargs):
        tool_weights.append(kwargs["profile"]["weight_kg"])
        return await execute(*args, **kwargs)

    monkeypatch.setattr(agent, "execute_tools", capture)

    def ask(text):
        return asyncio.run(agent.run_chat(db, text, "demo", live_external=False))

    first = ask("制定减脂饮食计划，身高175cm，30岁，久坐办公，花生过敏，口味清淡")
    assert first["workflow"]["missing"] == ["weight_kg"]
    second = ask("卧推 60kg，做了3组")
    assert second["status"] == "waiting_information" and "体重" in second["answer"]
    assert not second["tool_results"] and not second["draft_plan"] and not tool_weights
    assert db.runs()[0]["workflow"]["missing"] == ["weight_kg"]
    final = ask("我的体重是 72kg")
    assert final["status"] == "ready" and final["workflow"]["resumed"]
    assert "花生" in final["workflow"]["collected"]["restrictions"]
    assert tool_weights == [72] and any(t["name"] == "suggest_training_meal" for t in final["tool_results"])
    assert db.profile() == original and not db.sessions() and db.active_plan() is None
    with db.connection() as conn:
        assert conn.execute("SELECT count(*) FROM plans").fetchone()[0] == 0
