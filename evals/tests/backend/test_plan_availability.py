"""Current-task facts cannot silently change a saved profile or a different draft."""
from uuid import uuid4

import pytest

from backend.app.coaching_workflow import availability_changes, prepare_workflow
from backend.app.store import Conflict, Store


@pytest.mark.parametrize(("text", "expected"), [
    ("今天没有搭档和场地", {"has_partner": False, "has_court": False}),
    ("一个人，在家", {"has_partner": False, "has_court": False}),
    ("没有场地，不过刚订到了球场", {"has_court": True}),
    ("有场地，但球场被取消了", {"has_court": False}),
    ("搭档临时来不了", {"has_partner": False}),
    ("搭档可以来了", {"has_partner": True}),
    ("器材是球拍，无伤痛", {}),
    ("假如有搭档，会怎样？", {}),
    ("不确定有没有场地", {}),
    ("搭档可能能来", {}),
    ("刚订到球场，搭档可能能来", {"has_court": True}),
    ("今天没订到球场", {"has_court": False}),
    ("没有订到球场", {"has_court": False}),
    ("球场还没订到", {"has_court": False}),
    ("刚订到球场", {"has_court": True}),
    ("希望能订到球场", {}),
    ("我想有搭档", {}),
    ("搭档说不来了", {"has_partner": False}),
    ("假如有场地的话，今天能安排什么", {}),
    ("昨天有场地，今天没有球场", {"has_court": False}),
    ("我还没订到球场，还是自己练", {"has_court": False}),
    ("怎么制定一个有场地的计划？", {}),
])
def test_extract_only_explicit_availability(text, expected):
    assert availability_changes(text) == expected


def test_three_turn_intake_and_cancel_are_scoped(tmp_path):
    db = Store(tmp_path / "intake.sqlite3")
    profile = db.select_sport("badminton")

    def send(text, intent="sport_qa"):
        row = prepare_workflow(db, text, intent, None, profile, knowledge_mode="rag")
        assert row is not None
        db.save_run({"run_id": uuid4().hex, "sport": "badminton", "workflow": row})
        return row

    first = send("制定高远球练习计划，只有15分钟，没场地，没有搭档", "plan_create")
    assert first["status"] == "waiting_information"
    second = send("刚订到球场了")
    assert second["collected"]["has_court"] is True
    assert "has_court" not in second["missing"]
    assert prepare_workflow(db, "搭档能来了", "sport_qa", None, profile, knowledge_mode="wiki") is None
    third = send("搭档又不来了，球场被取消了")
    assert third["status"] == "waiting_information"
    assert third["collected"]["has_court"] is False
    assert third["collected"]["has_partner"] is False
    assert third["collected"]["available_minutes"] == 15
    assert send("取消本次计划", "cancel_draft")["status"] == "cancelled"
    assert prepare_workflow(db, "器材是球拍，无伤痛", "sport_qa", None, profile) is None
    assert db.profile() == profile and db.active_plan() is None


def test_cancel_without_repeating_the_plan_name(tmp_path):
    db = Store(tmp_path / "intake.sqlite3")
    first = prepare_workflow(db, "制定训练计划，只有15分钟，没场地", "plan_create", None, db.profile())
    db.save_run({"run_id": "intake", "sport": "fitness", "workflow": first})
    cancel = prepare_workflow(db, "请取消吧", "cancel_draft", None, db.profile())
    assert cancel and cancel["status"] == "cancelled"


@pytest.mark.parametrize("field", ["has_partner", "has_court"])
def test_no_exception_for_unchanged_or_untrusted_drafts(tmp_path, field):
    db = Store(tmp_path / "draft.sqlite3")
    profile = db.profile()
    block = {"minutes": 10, "requires_court": field == "has_court", "requires_partner": field == "has_partner"}
    proposal = {"sport": profile["sport"], "blocks": [block], "temporary_availability": [field]}
    eligible = {**profile, field: True}
    db.save_profile(eligible)
    ordinary = db.save_draft(proposal, 0, eligible)
    assert "temporary_availability" not in ordinary
    db.save_profile(profile)
    with pytest.raises(Conflict):
        db.confirm(ordinary["id"], 0)

    # Even an exception cannot relax a negative restriction on this specific draft.
    blocked = db.save_draft(proposal, 0, profile, temporary_availability=[field])
    with pytest.raises(Conflict):
        db.confirm(blocked["id"], 0)
    assert db.active_plan() is None
    temporary = db.save_draft(proposal, 0, eligible, temporary_availability=[field])
    assert db.confirm(temporary["id"], 0)["status"] == "active"
    assert db.profile() == profile
    with pytest.raises(Conflict):
        db.confirm(ordinary["id"], 0)
