from pathlib import Path
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.coaching_workflow import prepare_workflow
from app.store import Store


def save(db, workflow):
    db.save_run({"run_id": str(uuid4()), "sport": db.profile()["sport"], "workflow": workflow})


def test_training_intake_reuses_profile_and_resumes(tmp_path):
    db = Store(tmp_path / "s.db")
    first = prepare_workflow(db, "制定训练计划，减脂", "plan_create", None, db.profile())
    assert first["status"] == "waiting_information"
    assert first["missing"] == ["equipment", "injury_status"]
    assert len(first["questions"]) <= 3
    save(db, first)
    second = prepare_workflow(db, "在家徒手，无伤痛，每周4天，30分钟", "sport_qa", None, db.profile())
    assert second["status"] == "ready" and second["resumed"]
    assert second["collected"]["goal"] == "减脂"
    assert second["profile_overlay"]["days_per_week"] == 4
    assert second["profile_overlay"]["goal"] == "减脂"
    assert db.profile()["equipment"] == ""


def test_nutrition_collects_bounded_questions_and_corrections(tmp_path):
    db = Store(tmp_path / "s.db")
    first = prepare_workflow(db, "饮食计划：体重70kg，身高175cm，30岁，目标减脂", "plan_create", None, db.profile())
    assert "weight_kg" not in first["missing"]
    assert first["missing"] == ["activity", "restrictions", "taste"]
    save(db, first)
    second = prepare_workflow(db, "更正体重72kg，久坐办公，无过敏无忌口，口味清淡", "sport_qa", None, db.profile())
    assert second["status"] == "ready" and second["collected"]["weight_kg"] == 72
    assert second["sources"]["height_cm"] == "user_message"


def test_invalid_body_measurements_never_become_facts(tmp_path):
    db = Store(tmp_path / "s.db")
    state = prepare_workflow(db, "饮食计划，身高1.75米，体重140斤，12岁", "sport_qa", None, db.profile())
    assert state["invalid"] and state["status"] == "waiting_information"
    assert not {"height_cm", "weight_kg", "age"} & state["collected"].keys()
    save(db, state)
    again = prepare_workflow(db, "久坐办公，无过敏，口味清淡", "sport_qa", None, db.profile())
    assert again["status"] == "waiting_information"
    assert {"height_cm", "weight_kg", "age"} <= set(again["missing"])


def test_nutrition_restrictions_are_added_across_turns(tmp_path):
    db = Store(tmp_path / "s.db")
    profile = {**db.profile(), "restrictions": "花生过敏，素食"}
    first = prepare_workflow(db, "制定饮食计划，不吃鱼", "sport_qa", None, profile)
    save(db, first)
    second = prepare_workflow(db, "对鸡蛋也过敏，口味清淡，没有其他忌口", "sport_qa", None, profile)
    save(db, second)
    third = prepare_workflow(db, "口味清淡，没别的不吃", "sport_qa", None, profile)
    assert third["resumed"]
    assert all(text in third["collected"]["restrictions"] for text in ("花生过敏", "素食", "不吃鱼", "鸡蛋也过敏"))


def test_owner_scope_sport_scope_cancellation_and_safety(tmp_path):
    path = tmp_path / "s.db"
    owner, other = Store(path, user_id="one"), Store(path, user_id="two")
    first = prepare_workflow(owner, "训练计划", "plan_create", None, owner.profile())
    save(owner, first)
    assert prepare_workflow(other, "在家徒手，无伤痛", "sport_qa", None, other.profile()) is None
    assert prepare_workflow(owner, "疼痛还要继续吗", "safety", None, owner.profile()) is None
    assert prepare_workflow(owner, "卧推怎么做", "sport_qa", None, owner.profile()) is None
    cancelled = prepare_workflow(owner, "取消本次计划", "cancel_draft", None, owner.profile())
    assert cancelled["status"] == "cancelled"
    save(owner, cancelled)
    assert prepare_workflow(owner, "无伤痛", "sport_qa", None, owner.profile()) is None
    owner.select_sport("badminton")
    assert prepare_workflow(owner, "无伤痛", "sport_qa", None, owner.profile()) is None


def test_single_meal_is_not_an_intake_questionnaire(tmp_path):
    db = Store(tmp_path / "s.db")
    for message in ("推荐素食晚餐", "搭配早餐", "晚餐吃什么"):
        assert prepare_workflow(db, message, "sport_qa", "meal", db.profile()) is None
    assert prepare_workflow(db, "帮我制定一周食谱", "sport_qa", "meal", db.profile())["kind"] == "nutrition"


def test_unlabelled_units_are_accepted_only_in_nutrition_context(tmp_path):
    db = Store(tmp_path / "s.db")
    first = prepare_workflow(db, "制定饮食计划", "sport_qa", None, db.profile())
    save(db, first)
    second = prepare_workflow(db, "175cm，70kg，30岁，每周三天", "plan_create", None, db.profile())
    assert second["kind"] == "nutrition"
    assert second["collected"]["height_cm"] == 175
    assert second["collected"]["weight_kg"] == 70
    assert second["collected"]["age"] == 30
    assert second["collected"]["days_per_week"] == 3
    other = Store(tmp_path / "other.db")
    training = prepare_workflow(other, "训练计划，卧推60kg，每周三天", "plan_create", None, other.profile())
    assert "weight_kg" not in training["collected"]
