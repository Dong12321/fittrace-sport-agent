import asyncio

from backend.app.agent import run_chat
from backend.app.coaching_workflow import prepare_workflow
from backend.app.intent import classify_by_rules
from backend.app.store import Store


def test_no_injury_denial_does_not_trigger_safety_and_intake_resumes(tmp_path):
    db = Store(tmp_path / "intake.sqlite3")
    first = asyncio.run(run_chat(db, "制定训练计划", "demo"))
    assert first["status"] == "waiting_information" and not first["draft_plan"]
    reply = "目标增肌，器材：哑铃，没有伤痛，每周三天，每次45分钟"
    decision = classify_by_rules(reply)
    assert not decision or decision.primary_intent != "safety"
    second = asyncio.run(run_chat(db, reply, "demo"))
    assert second["workflow"]["status"] == "ready" and second["draft_plan"]
    assert db.active_plan() is None
    # Following ordinary questions must not crash on a stored workflow=None.
    asyncio.run(run_chat(db, "卧推动作要领", "demo"))
    assert asyncio.run(run_chat(db, "它怎么发力", "demo"))["answer"]


def test_meal_shortcut_keeps_pending_nutrition_context(tmp_path):
    db = Store(tmp_path / "nutrition.sqlite3")
    first = prepare_workflow(db, "我想制定减脂饮食计划", "sport_qa", "meal", db.profile())
    db.save_run({"run_id": "nutrition-first", "sport": "fitness", "workflow": first})
    reply = "30岁，165cm，60kg，日常久坐，花生过敏，不吃鱼，喜欢清淡口味"
    second = prepare_workflow(db, reply, "sport_qa", "meal", db.profile())
    assert second["status"] == "ready"
    assert "花生过敏" in second["collected"]["restrictions"]


def test_generated_plan_gets_only_one_constraint_repair(tmp_path, monkeypatch):
    from backend.app import providers
    db = Store(tmp_path / "repair.sqlite3")
    db.save_profile({**db.profile(), "goal": "提高体能", "equipment": "徒手", "injury_status": "无伤痛"})
    calls = []
    async def select(*args):
        return [], []
    async def generate(payload):
        calls.append(payload)
        return {"answer": "练习草稿需确认", "plan": {"title": "徒手基础", "rationale": "按条件练习", "sport": "fitness",
            "blocks": [{"name": "基础练习", "minutes": 40 if len(calls) == 1 else 20,
                        "instructions": "适度练习，出现不适停止"}], "source_ids": []}}
    monkeypatch.setattr(providers, "select_bailian_tools", select)
    monkeypatch.setattr(providers, "generate_bailian", generate)
    run = asyncio.run(run_chat(db, "安排30分钟训练", "bailian", live_external=False))
    assert len(calls) == 2 and "validation_feedback" in calls[1]
    assert run["draft_plan"]["total_minutes"] == 20 and db.active_plan() is None
    assert any(s["node"] == "generation_repair" for s in run["trace"])
