"""Issue 009. Verify the user's decision and actual saved state, including bad model output."""
import asyncio
from copy import deepcopy
import json

import pytest

from backend.app import agent
from backend.app.store import Conflict, Store


def account(tmp_path, *, equipment="哑铃、杠铃和卧推凳"):
    db = Store(tmp_path / "training.sqlite3")
    original = db.save_profile({**db.profile(), "sport": "fitness", "goal": "日常运动",
                                "equipment": equipment, "injury_status": "无伤痛", "available_minutes": 30})
    return db, original


def ask(db, message, **options):
    return asyncio.run(agent.run_chat(db, message, "demo", live_external=False, **options))


def plans(db):
    with db.connection() as conn:
        return [json.loads(r[0]) for r in conn.execute("SELECT body FROM plans ORDER BY id")]


def mock_workout(title="杠铃卧推", instructions="使用杠铃和卧推凳完成", **extra):
    return {"answer": "模拟草稿", "plan": {"title": "计划", "rationale": "测试",
            "sport": "fitness", "blocks": [{"name": title, "instructions": instructions,
            "minutes": 15, "requires_partner": False, "requires_court": False, **extra}], "source_ids": []}}


@pytest.mark.parametrize("text,shortcut", [
    ("讲解训练前热身，不要给我安排计划", None),
    ("我想了解热身原理，不用帮我安排训练计划。", "plan"),
    ("只讲热身，不要安排计划", "plan"),
    ("如何制定一个适合我的训练计划？", "plan"),
    ("高远球怎么练？我只有20分钟", "plan"),
])
def test_information_only_never_invokes_the_planner(tmp_path, text, shortcut):
    db, original = account(tmp_path)
    r = ask(db, text, action=shortcut)
    assert r["intent"] == "sport_qa" and r["answer"].strip()
    assert not r.get("draft_plan") and not r.get("workflow")
    assert "prepare_training_plan" not in [t["name"] for t in r.get("tool_results", [])]
    assert not plans(db) and not db.sessions() and db.profile() == original


@pytest.mark.parametrize("text", ["今天只能徒手", "今天在家徒手", "今天没有器材", "今天手边没有任何器械"])
def test_temporary_conditions_reach_planner_and_storage(tmp_path, text):
    db, original = account(tmp_path)
    r = ask(db, "请给我安排一份训练计划，" + text + "，只有15分钟")
    p = r["draft_plan"]
    tool = next(t["result"] for t in r["tool_results"] if t["name"] == "prepare_training_plan")
    assert r["workflow"]["sources"]["equipment"] == "user_message"
    for source in (r["workflow"]["collected"], tool, p["constraints"], plans(db)[0]["constraints"]):
        assert "徒手" in source["equipment"] and "杠铃" not in source["equipment"]
        assert source["available_minutes"] == 15
    assert 0 < p["total_minutes"] <= 15 and db.active_plan() is None
    assert db.confirm(p["id"], p["base_version"])["status"] == "active"
    assert db.profile() == original and not db.sessions()


def test_removing_one_item_preserves_other_conditions_and_resets_next_time(tmp_path):
    db, original = account(tmp_path)
    r = ask(db, "请给我制定训练计划，今天没有哑铃，只有20分钟")
    limits = r["draft_plan"]["constraints"]
    assert "哑铃" not in limits["equipment"] and "杠铃" in limits["equipment"] and "卧推凳" in limits["equipment"]
    assert limits["available_minutes"] == 20
    plan = db.confirm(r["draft_plan"]["id"], 0)
    other = ask(db, "请给我制定一个新的训练计划")["draft_plan"]
    assert other["constraints"]["equipment"] == original["equipment"]
    assert other["constraints"]["available_minutes"] == original["available_minutes"]
    assert db.active_plan()["id"] == plan["id"] and db.profile() == original


def test_invalid_generation_cannot_write_and_valid_control_can_confirm(tmp_path, monkeypatch):
    db, original = account(tmp_path, equipment="徒手")
    monkeypatch.setattr(agent, "generate_demo", lambda payload: mock_workout())
    r = ask(db, "给我制定20分钟的训练计划，我只能徒手")
    assert not plans(db) and not r["draft_plan"] and "未保存" in r["answer"]
    assert db.profile() == original and db.active_plan() is None
    monkeypatch.setattr(agent, "generate_demo", lambda payload: mock_workout("徒手动作", "不需要杠铃，按熟悉的动作练习"))
    good = ask(db, "请重新制定训练计划，器材为徒手，无伤痛")["draft_plan"]
    assert good["status"] == "draft" and db.active_plan() is None
    assert db.confirm(good["id"], 0)["version"] == db.confirm(good["id"], 0)["version"] == 1


def test_old_incompatible_draft_cannot_replace_active_plan(tmp_path):
    db, original = account(tmp_path, equipment="徒手")
    approved = ask(db, "请安排一次训练计划")["draft_plan"]
    active = db.confirm(approved["id"], 0)
    # Simulate import of an old pre-fix row without relying on the new save-time guard.
    stale = deepcopy(approved)
    stale.update(id="old", base_version=1, version=2, total_minutes=15, blocks=mock_workout()["plan"]["blocks"])
    with db.connection() as conn:
        conn.execute("INSERT INTO plans(id,body,base_version,created_at,user_id) VALUES(?,?,?,?,?)",
                     ("old", json.dumps(stale), 1, "2020-01-01", db.user_id))
    previous = plans(db)
    with pytest.raises(Conflict):
        db.confirm("old", 1)
    assert db.active_plan() == active and plans(db) == previous and db.profile() == original


def test_ambiguous_followup_asks_only_for_conflicting_field(tmp_path):
    db, original = account(tmp_path)
    one = ask(db, "帮我制定训练计划，只有15分钟，没有搭档，还不确定有没有哑铃")
    assert not one.get("draft_plan") and one["status"] == "waiting_information"
    assert one["workflow"]["missing"] == ["equipment"] and len(one["workflow"]["questions"]) == 1
    two = ask(db, "确认了，今天只能徒手")
    limits = two["draft_plan"]["constraints"]
    assert limits["available_minutes"] == 15 and not limits["has_partner"] and "徒手" in limits["equipment"]
    assert db.profile() == original and not db.active_plan()


def test_revision_keeps_other_facts_and_cannot_revive_old_draft(tmp_path):
    db, original = account(tmp_path)
    r = ask(db, "给我安排训练计划，今天只有15分钟，只有哑铃，没场地，没有搭档")
    original_draft = r["draft_plan"]
    assert original_draft["constraints"]["equipment"] == "哑铃"
    changed = ask(db, "我改主意了，器材换成弹力带")
    assert changed["intent"] == "plan_adjust" and changed["draft_plan"]
    second = changed["draft_plan"]
    limits = second["constraints"]
    assert limits["goal"] == original["goal"]
    assert limits["equipment"] == "弹力带" and limits["available_minutes"] == 15
    assert not limits["has_court"] and not limits["has_partner"]
    assert db.active_plan() is None and db.profile() == original
    with pytest.raises(Conflict):
        db.confirm(original_draft["id"], 0)
    assert db.confirm(second["id"], 0)["status"] == "active"
    independent = ask(db, "请再制定一个新计划")["draft_plan"]
    assert independent["constraints"]["available_minutes"] == original["available_minutes"]
    assert independent["constraints"]["equipment"] == original["equipment"]


def test_one_time_gear_and_longer_time_require_explicit_confirmation(tmp_path, monkeypatch):
    db, original = account(tmp_path, equipment="徒手")
    def fixture(payload):
        reply = mock_workout("弹力带练习", "使用弹力带", required_equipment=["弹力带"])
        reply["plan"]["blocks"][0]["minutes"] = 40
        return reply
    monkeypatch.setattr(agent, "generate_demo", fixture)
    r = ask(db, "请制定一个训练计划，今天有弹力带，能练45分钟。")
    p = r["draft_plan"]
    assert p and p["temporary_equipment"] == ["弹力带"] and p["temporary_minutes"]
    assert db.profile() == original and not db.active_plan()
    assert db.confirm(p["id"], 0)["status"] == "active" and db.profile() == original
    assert db.confirm(p["id"], 0)["version"] == 1
    other = ask(db, "重新制定训练计划")
    assert not other["draft_plan"] and db.active_plan()["id"] == p["id"]


def test_bad_model_retry_only_saves_the_valid_alternative(tmp_path, monkeypatch):
    from backend.app import providers
    db, original = account(tmp_path, equipment="徒手")
    attempts = []

    async def generate(payload):
        attempts.append(payload)
        if len(attempts) == 1:
            return mock_workout()
        return mock_workout("徒手练习", "无需哑铃")

    async def select(*args):
        return [], []

    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "select_bailian_tools", select)
    r = asyncio.run(agent.run_chat(db, "安排一次训练计划", "bailian", live_external=False))
    assert len(attempts) == 2 and "器材" in attempts[1]["validation_feedback"]
    assert r["draft_plan"]["blocks"][0]["name"] == "徒手练习"
    assert len(plans(db)) == 1 and not db.active_plan() and db.profile() == original


def test_public_api_owner_revises_and_confirms_only_the_new_draft(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main

    from collections import defaultdict, deque
    monkeypatch.setattr(main, "_auth_attempts", defaultdict(deque))
    owner, other = TestClient(main.app), TestClient(main.app)
    for client, user in ((owner, "test_owner"), (other, "test_friend")):
        response = client.post("/api/auth/register", json={"username": user, "password": "local-test-only-123"})
        assert response.status_code == 200, response.text
    p = owner.get("/api/state").json()["profile"]
    p.update(goal="保持体能", injury_status="无伤痛", equipment="哑铃", available_minutes=30,
             has_partner=True, has_court=False)
    assert owner.put("/api/profile", json=p).status_code == 200

    def chat(text):
        response = owner.post("/api/chat", json={"message": text, "provider": "demo"})
        assert response.status_code == 200, response.text
        return response.json()["draft_plan"]

    def confirm(client, draft):
        return client.post(f"/api/plans/{draft['id']}/confirm", json={"expected_version": draft["base_version"]})

    old = chat("请安排15分钟的训练计划，刚订到球场，但搭档今天来不了")
    revised = chat("器材换成弹力带")
    assert revised["revision_of"] == old["id"] and revised["status"] == "draft"
    c = revised["constraints"]
    assert c["has_court"] and not c["has_partner"]
    assert c["available_minutes"] == 15 and c["equipment"] == "弹力带"
    assert confirm(other, revised).status_code == 404
    assert confirm(owner, old).status_code == 409
    assert owner.get("/api/state").json()["active_plan"] is None
    for _ in range(2):
        assert confirm(owner, revised).status_code == 200
    following = chat("请重新制定一份训练计划")
    assert following["base_version"] == 1 and following["constraints"] == p
    state = owner.get("/api/state").json()
    assert state["active_plan"]["id"] == revised["id"] and state["profile"] == p
    assert not state["sessions"] and not other.get("/api/state").json()["runs"]


def test_ambiguous_revision_carries_prior_draft_until_clarified(tmp_path):
    db, original = account(tmp_path)
    old = ask(db, "给我一份训练计划，今天没有场地，只有弹力带，搭档来不了")["draft_plan"]
    waiting = ask(db, "时间改成15分钟还是30分钟，我还没确定")
    assert waiting["status"] == "waiting_information"
    assert waiting["workflow"]["missing"] == ["available_minutes"]
    assert not waiting.get("draft_plan") and not waiting.get("tool_results")
    assert db.is_pending_draft(old["id"], "fitness") and len(plans(db)) == 1
    second = ask(db, "定了，就练一刻钟")["draft_plan"]
    assert second["revision_of"] == old["id"]
    assert second["constraints"] == {**old["constraints"], "available_minutes": 15}
    assert not db.is_pending_draft(old["id"], "fitness")
    assert db.profile() == original and db.active_plan() is None


def test_explaining_plan_duration_does_not_replace_ready_draft(tmp_path):
    db, original = account(tmp_path)
    old = ask(db, "请给我安排训练计划，今天可以练20分钟")["draft_plan"]
    for text in ("为什么计划要20分钟？", "训练计划里的20分钟是什么意思？"):
        result = ask(db, text, action="plan")
        assert result["intent"] == "sport_qa" and not result.get("draft_plan")
        assert not result.get("workflow") and db.is_pending_draft(old["id"], "fitness")
    assert len(plans(db)) == 1 and db.profile() == original and not db.active_plan()


def test_fitness_demo_uses_time_for_practice_without_a_court(tmp_path):
    db, original = account(tmp_path)
    plan = ask(db, "请安排15分钟的健身训练计划，今天在家只能徒手")["draft_plan"]
    main = max(plan["blocks"], key=lambda b: b["minutes"])
    assert "徒手" in main["name"] and "练习" in main["instructions"]
    assert not main["requires_court"] and not main["requires_partner"]
    assert not main["required_equipment"] and db.profile() == original


def test_second_bad_generation_is_blocked_without_changing_prior_plan(tmp_path, monkeypatch):
    from backend.app import providers

    db, original = account(tmp_path, equipment="徒手")
    approved = ask(db, "安排一份训练计划")["draft_plan"]
    active = db.confirm(approved["id"], 0)
    old = ask(db, "另做一份15分钟训练计划，没场地，没搭档")["draft_plan"]
    previous = plans(db)
    attempts = []

    async def generate(payload):
        attempts.append(payload)
        return mock_workout() if len(attempts) == 1 else mock_workout("双人对练", "让搭档配合")

    async def select(*args):
        return [], []

    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "select_bailian_tools", select)
    r = asyncio.run(agent.run_chat(db, "时间改成20分钟", "bailian", live_external=False))
    assert len(attempts) == 2 and "器材" in attempts[1]["validation_feedback"]
    assert r["status"] == "blocked" and "搭档" in r["answer"] and not r["draft_plan"]
    assert db.is_pending_draft(old["id"], "fitness") and plans(db) == previous
    assert db.active_plan() == active and db.profile() == original and not db.sessions()
