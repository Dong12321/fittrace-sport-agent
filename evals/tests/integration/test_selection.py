"""Only the original request is typed. The remaining controls bind to the server's task."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.app import agent, main, providers
from backend.app.store import Store
from backend.app.plan_limits import equipment_set, GYM_KIT, update_equipment, check_equipment, PlanLimitError


@pytest.fixture()
def client(monkeypatch):
    async def context(path, owner, sport, steps, parent):
        db = Store(path, user_id=owner)
        return dict(profile=db.profile(sport), sessions=db.sessions(), active_plan=db.active_plan(sport))
    monkeypatch.setattr(agent, "read_context", context)
    main._auth_attempts.clear()
    main._chat_attempts.clear()
    monkeypatch.setenv("SPORT_AGENT_CHAT_RPM", "80")
    with TestClient(main.app) as c:
        assert c.post("/api/auth/register", json={"username": "sheet-tester", "password": "offline-test-only"}).is_success
        yield c


def ask(client, text, mode="rag", provider="demo"):
    r = client.post("/api/chat", json={"provider": provider, "knowledge_mode": mode, "message": text})
    assert r.is_success, r.text
    return r.json()


def submit(client, run, values, mode="rag", expected=200):
    r = client.post("/api/chat/" + run["run_id"] + "/select", json={"knowledge_mode": mode, "values": values})
    assert r.status_code == expected, r.text
    return r.json()


def keys(run):
    return [row["key"] for row in run["interaction"]["fields"]]


RETURN = "我停练几个月了，之前推过55kg，帮我制定一份复健计划"
TRAINING = {"equipment": ["健身房常用器械"], "injury_status": "无伤痛"}
DIET = {"goal": "增肌", "height_cm": 172, "weight_kg": 65.5, "age": 27, "taste": "家常中餐",
        "activity": "经常走动", "restrictions": ["不吃蛋", "花生"]}


def test_one_request_to_confirmable_draft_and_no_profile_write(client):
    original = client.get("/api/state").json()["profile"]
    r = ask(client, RETURN)
    assert keys(r) == ["equipment", "injury_status"] and not r["other_answer"]
    assert not r["draft_plan"]
    done = submit(client, r, TRAINING)
    assert done["display_message"] == RETURN and done["continuation_of"] == r["run_id"]
    assert done["workflow"]["return_context"]["historical_load"] == "55kg"
    assert "interaction" not in done
    draft = done["draft_plan"]
    assert draft["total_minutes"] == original["available_minutes"] and "55kg" not in str(draft)
    assert set(draft["temporary_equipment"]) == set(GYM_KIT)
    assert not client.get("/api/state").json()["active_plan"]
    submit(client, r, TRAINING, expected=409)
    for _ in range(2):
        confirmed = client.post("/api/plans/" + draft["id"] + "/confirm", json={"expected_version": 0})
        assert confirmed.is_success
    state = client.get("/api/state").json()
    assert state["profile"] == original and state["active_plan"]["version"] == 1


@pytest.mark.parametrize(("sport", "goal", "items"), [
    ("fitness", "提升力量", ["杠铃"]),
    ("badminton", "后场步法", ["球拍和羽毛球"]),
    ("basketball", "运球", ["篮球"]),
])
def test_all_sports(client, sport, goal, items):
    assert client.put("/api/profile/sport", json={"sport": sport}).is_success
    r = ask(client, "请安排一次训练计划")
    values = dict(TRAINING, equipment=items, goal=goal)
    if sport != "fitness":
        values.update(has_court="有场地", has_partner="自己练")
    done = submit(client, r, values)
    constraints = done["draft_plan"]["constraints"]
    assert constraints["sport"] == sport and constraints["goal"] == goal
    assert constraints["equipment"] == items[0] and constraints["has_partner"] is False
    assert constraints["has_court"] == (sport != "fitness")
    assert not client.get("/api/state").json()["profile"]["has_court"]


def test_no_unconfirmed_facts_and_constraints(client):
    r = ask(client, RETURN)
    for bad in [{"equipment": ["徒手"]}, dict(TRAINING, equipment=["所有"]), dict(TRAINING, equipment=["徒手", "哑铃"]),
                dict(TRAINING, available_minutes=120), dict(TRAINING, injury_status=True)]:
        submit(client, r, bad, expected=422)
    done = submit(client, r, {"injury_status": "有伤痛或医嘱限制"})
    assert done["intent"] == "safety" and not done["draft_plan"]
    assert not done.get("interaction") and not done["tool_results"]
    assert not client.get("/api/state").json()["active_plan"]


def test_nutrition_once_and_parallel_with_sport(client):
    r = ask(client, "帮我制定饮食计划")
    assert set(keys(r)) == set(DIET)
    for key, bad in [("age", 14), ("age", 21.5), ("height_cm", 1.7), ("weight_kg", "50"), ("restrictions", [])]:
        submit(client, r, {**DIET, key: bad}, expected=422)
    d = submit(client, r, DIET)
    assert d["workflow"]["kind"] == "nutrition" and not d["draft_plan"]
    r = ask(client, "安排训练计划和一周饮食计划")
    assert "nutrition_goal" in keys(r)
    full = submit(client, r, dict(DIET, **TRAINING, nutrition_goal="减脂"))
    assert full["draft_plan"] and full["nutrition_workflow"]["status"] == "ready"
    assert full["draft_plan"]["constraints"]["goal"] == "增肌"
    assert full["nutrition_workflow"]["collected"]["goal"] == "减脂"
    for item in (d, full):
        meals = [a for a in item["tool_results"] if a["name"] == "suggest_training_meal"]
        assert len(meals) == 3
        assert all({"蛋", "花生"} <= set(m["arguments"]["exclusions"]) for m in meals)
        assert not item.get("interaction")
    assert client.get("/api/state").json()["profile"]["weight_kg"] is None


def test_scope_mode_staleness_and_cancellation(client):
    r = ask(client, RETURN, "wiki")
    submit(client, r, TRAINING, "rag", 409)
    with TestClient(main.app) as other:
        assert other.post("/api/auth/register", json={"username": "sheet-other", "password": "another-test-pass"}).is_success
        submit(other, r, TRAINING, "wiki", 409)
    assert client.put("/api/profile/sport", json={"sport": "badminton"}).is_success
    submit(client, r, TRAINING, "wiki", 409)
    assert client.put("/api/profile/sport", json={"sport": "fitness"}).is_success
    ask(client, "取消本次计划", "wiki")
    submit(client, r, TRAINING, "wiki", 409)
    assert not client.get("/api/state").json()["active_plan"]


def test_no_more_does_not_drop_intent_and_gym_is_bounded(client):
    r = ask(client, "停练了一阵，想要一份复健计划")
    assert r["workflow"]["return_context"]["returning"]
    more = ask(client, "不需要补充了")
    assert more["workflow"]["initial_request"] == r["message"]
    assert more["workflow"]["missing"] == ["injury_status"] and not more["draft_plan"]
    assert ask(client, "无伤痛")["draft_plan"]
    assert not equipment_set(update_equipment("在健身房", "").value)
    for text in ("健身房，常用器械都有", "器材健身房都有，直接推荐", "健身房器材齐全",
                 "三个月没练，没有伤痛，健身房器材齐全，帮忙安排训练"):
        g = update_equipment(text, "").value
        assert equipment_set(g) == set(GYM_KIT)
        check_equipment({"required_equipment": ["哑铃凳或平板凳", "器械推胸"]}, {"equipment": g})
        with pytest.raises(PlanLimitError):
            check_equipment({"required_equipment": ["器械髋伸机"]}, {"equipment": g})
    assert equipment_set(update_equipment("健身房只有杠铃", "").value) == {"杠铃"}
    assert not equipment_set(update_equipment("健身房的器材不全", "").value)
    assert not equipment_set(update_equipment("健身房器材都有吗？", "").value)


def test_disambiguate_without_typing(client):
    original = "想练卧推"
    r = ask(client, original)
    assert "看动作讲解" in r["interaction"]["options"]
    submit(client, r, {"choice": "确认采用这份计划"}, expected=422)
    lesson = submit(client, r, {"choice": "看动作讲解"})
    assert lesson["intent"] == "sport_qa" and lesson["request_understanding"]["topic"] == "卧推"
    assert not lesson["draft_plan"] and not lesson.get("interaction")
    form = submit(client, ask(client, original), {"choice": "安排专项训练"})
    assert keys(form) == ["equipment", "injury_status"]
    done = submit(client, form, TRAINING)
    assert "卧推" in done["draft_plan"]["constraints"]["goal"]
    assert done["display_message"] == original


def test_ambiguous_trend(client, monkeypatch):
    from backend.app import function_tools
    async def trend(path, uid, sport, name, args):
        if args["exercise"] == "哑铃卧推":
            return {"status": "empty", "days": args["days"]}
        return {"status": "ambiguous", "days": args["days"], "choices": ["哑铃卧推", "杠铃卧推"]}
    monkeypatch.setattr(function_tools, "call_local_tool", trend)
    r = ask(client, "看看我近两周的卧推趋势")
    assert r["interaction"]["type"] == "trend"
    selected = submit(client, r, {"choice": "哑铃卧推"})
    assert selected["tool_results"][0]["arguments"] == {"exercise": "哑铃卧推", "days": 14}
    assert not selected.get("interaction")


def test_two_bad_equipment_proposals_use_an_independent_checked_fallback(client, monkeypatch):
    seen = []
    async def unexpected(*args, **kwargs):
        pytest.fail("fixed form should not ask a model to select tools again")
    async def generate(payload):
        seen.append(payload)
        return {"answer": "不可展示的错误建议", "plan": dict(sport="fitness", title="错误方案", rationale="测试",
                blocks=[{"name": "器械髋伸机练习", "instructions": "错误动作", "minutes": 15,
                         "required_equipment": ["器械髋伸机"]}])}
    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "select_bailian_tools", unexpected)
    monkeypatch.setattr(providers, "rag_embedder", lambda: None)
    r = ask(client, RETURN, provider="bailian")
    done = submit(client, r, TRAINING)
    assert len(seen) == 2 and set(seen[0]["allowed_equipment"]) == set(GYM_KIT)
    assert "器械" in seen[1]["repair_instruction"] and "validation_feedback" in seen[1]
    assert not done.get("interaction") and "错误" not in str(done["draft_plan"]) + done["answer"]
    p = done["draft_plan"]
    assert all(not b["required_equipment"] for b in p["blocks"])
    assert p["total_minutes"] <= 30 and "恢复" in p["title"]
    state = client.get("/api/state").json()
    assert state["active_plan"] is None and state["profile"]["equipment"] == ""
    assert client.post("/api/plans/" + p["id"] + "/confirm", json={"expected_version": 0}).is_success


def test_typed_equipment_can_recover_a_rejected_plan(client, monkeypatch):
    original = agent.generate_demo
    monkeypatch.setattr(agent, "generate_demo", lambda payload: {
        "answer": "bad", "plan": {"sport": "fitness", "title": "测试", "rationale": "拒绝",
        "blocks": [{"name": "哑铃", "instructions": "使用哑铃", "minutes": 15}]}})
    blocked = ask(client, RETURN + "，无伤痛，在健身房")
    assert not blocked["draft_plan"] and keys(blocked) == ["equipment"]
    monkeypatch.setattr(agent, "generate_demo", original)
    repaired = ask(client, "杠铃")
    assert repaired["workflow"]["return_context"]["historical_load"] == "55kg"
    assert repaired["draft_plan"]["constraints"]["equipment"] == "健身房，杠铃"


def test_racing_sheet_post_does_not_create_two_drafts(client, monkeypatch):
    start = ask(client, RETURN)
    entered, release = Event(), Event()
    real = agent.generate_demo
    def gated(payload):
        entered.set()
        assert release.wait(10)
        return real(payload)
    monkeypatch.setattr(agent, "generate_demo", gated)
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(submit, client, start, TRAINING)
        try:
            assert entered.wait(10)
            # A second in-process client shares only the session, not the event loop.
            with TestClient(main.app, cookies=client.cookies) as second:
                submit(second, start, TRAINING, expected=409)
        finally:
            release.set()
        assert first.result()["draft_plan"]
    assert sum(bool(r["draft_plan"]) for r in client.get("/api/state").json()["runs"]) == 1


def test_prepared_profile_and_read_only_question_never_open_form(client):
    old = client.get("/api/state").json()["profile"]
    ready = {**old, "equipment": "球拍", "injury_status": "无伤痛", "goal": "日常活动"}
    assert client.put("/api/profile", json=ready).is_success
    r = ask(client, "安排训练")
    assert "interaction" not in r and r["draft_plan"]
    assert not ask(client, "我只想了解卧推动作，不要计划").get("interaction")
    assert client.get("/api/state").json()["profile"] == ready


def test_fulfilled_parallel_work_is_not_replayed_on_select(client):
    r = ask(client, "今天帮我安排训练和晚餐")
    assert any(t["kind"] == "meal" and t["status"] == "ok" for t in r["tasks"])
    assert "晚餐" in r["other_answer"]
    done = submit(client, r, dict(TRAINING, goal="保持体能"))
    assert done["draft_plan"]
    assert all(t["kind"] != "meal" for t in done["tasks"])
    assert all(tool["name"] != "suggest_training_meal" for tool in done["tool_results"])


def test_ambiguous_time_and_saved_restriction(client):
    saved = client.get("/api/state").json()["profile"]
    client.put("/api/profile", json={**saved, "equipment": "弹力带", "injury_status": "无伤痛", "restrictions": "不吃鱼"})
    r = ask(client, "目标提升力量，安排训练计划，可能15分钟也可能30分钟")
    assert keys(r) == ["available_minutes"]
    assert submit(client, r, {"available_minutes": 15})["draft_plan"]["total_minutes"] == 15
    r = ask(client, "制定一份饮食计划")
    assert "restrictions" not in keys(r)
    submit(client, r, DIET, expected=422)
    d = submit(client, r, {k: v for k, v in DIET.items() if k != "restrictions"})
    assert all("鱼" in a["arguments"]["exclusions"] for a in d["tool_results"] if a["name"] == "suggest_training_meal")

def assisted(client, message, *, provider="demo", mode="rag"):
    response = client.post("/api/chat", json={"provider": provider, "message": message, "auto_prepare": True,
                                                "knowledge_mode": mode})
    assert response.is_success, response.text
    return response.json()


def tap(client, run, values, *, expected=200):
    response = client.post(f'/api/chat/{run["run_id"]}/select',
                           json={"values": values, "quick": True, "knowledge_mode": run["knowledge_mode"]})
    assert response.status_code == expected, response.text
    return response.json()


@pytest.mark.parametrize(("sport", "goal"), [
    ("fitness", "保持体能"), ("basketball", "篮球基础"), ("badminton", "羽毛球基础"),
])
def test_assisted_design_needs_only_health_or_no_input(client, sport, goal):
    client.put("/api/profile/sport", json={"sport": sport})
    r = assisted(client, "帮我安排一次训练计划")
    rec = r["interaction"]["recommendation"]
    assert rec["defaults"] == {"goal": goal, "equipment": ["徒手"]}
    assert rec["pending"] == ["injury_status"]
    tap(client, r, {}, expected=422)
    done = tap(client, r, {"injury_status": "无伤痛"})
    assert done["draft_plan"]["constraints"]["equipment"] == "徒手"
    assert not done["draft_plan"].get("temporary_equipment")
    assert done["workflow"]["sources"]["goal"] == "default"
    assert done["workflow"]["sources"]["injury_status"] == "user_message"
    assert done["draft_plan"]["sport"] == sport
    assert not done.get("interaction")
    direct = assisted(client, "重新制定训练计划，无伤痛")
    assert direct["draft_plan"] and not direct.get("interaction")
    assert not client.get("/api/state").json()["profile"]["equipment"]


def test_assisted_return_user_can_override_suggestions(client):
    r = assisted(client, RETURN)
    rec = r["interaction"]["recommendation"]
    assert rec["pending"] == ["injury_status"] and set(rec["defaults"]) == {"equipment"}
    assert "恢复" in rec["lines"][0]
    assert not tap(client, r, {"injury_status": "有伤痛或医嘱限制"})["draft_plan"]
    r = assisted(client, RETURN)
    done = tap(client, r, TRAINING)
    assert done["draft_plan"] and done["workflow"]["sources"]["equipment"] == "user_message"
    assert set(done["draft_plan"]["temporary_equipment"]) == set(GYM_KIT)
    assert "55kg" not in str(done["draft_plan"])


def test_general_menu_and_personal_menu_do_not_guess_measurements_or_allergies(client):
    r = assisted(client, "给我制定饮食计划")
    rec = r["interaction"]["recommendation"]
    assert rec["pending"] == ["restrictions"]
    assert set(rec["optional"]) == {"age", "height_cm", "weight_kg", "activity"}
    tap(client, r, {}, expected=422)
    d = tap(client, r, {"restrictions": ["不吃蛋", "花生"]})
    assert d["workflow"]["general_menu"] and "通用" in d["answer"]
    assert not (set(rec["optional"]) & d["workflow"]["collected"].keys())
    meals = [a for a in d["tool_results"] if a["name"] == "suggest_training_meal"]
    assert len(meals) == 3 and all({"蛋", "花生"} <= set(m["arguments"]["exclusions"]) for m in meals)
    personal = assisted(client, "重新制定个性化饮食计划")
    assert not personal["interaction"]["recommendation"]["optional"]
    tap(client, personal, {"restrictions": ["不吃蛋"]}, expected=422)
    detailed = submit(client, personal, DIET)
    assert not detailed["workflow"].get("general_menu")
    assert not client.get("/api/state").json()["profile"]["weight_kg"]


def test_mixed_assisted_only_asks_for_unverified_personal_facts(client):
    r = assisted(client, "帮我安排一次训练计划和饮食计划")
    rec = r["interaction"]["recommendation"]
    assert set(rec["pending"]) == {"injury_status", "restrictions"}
    assert set(rec["defaults"]) == {"goal", "equipment", "nutrition_goal", "taste"}
    done = tap(client, r, {"injury_status": "无伤痛", "restrictions": ["无过敏、无忌口"]})
    assert done["draft_plan"] and done["nutrition_workflow"]["general_menu"]
    assert done["workflow"]["collected"]["goal"] != done["nutrition_workflow"]["collected"]["goal"]
    assert sum(t["name"] == "suggest_training_meal" for t in done["tool_results"]) == 3
    assert not done.get("interaction")


def test_model_selects_options_once_cannot_assert_health_equipment_or_body_facts(client, monkeypatch):
    calls, payloads = [], []
    async def suggest(context, choices):
        calls.append((context, choices))
        return {"goal": "提升力量", "approach": "基础力量练习", "equipment": ["杠铃"], "injury_status": "无伤痛",
                "activity": "久坐办公", "age": 40, "weight_kg": 62, "restrictions": "无", "taste": "口味清淡",
                "nutrition_goal": "均衡搭配"}
    async def generate(payload):
        payloads.append(payload)
        return agent.generate_demo(payload)
    monkeypatch.setattr(providers, "recommend_intake", suggest)
    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "rag_embedder", lambda: None)
    r = assisted(client, "帮我安排训练计划和饮食计划，想练得有劲些", provider="bailian")
    rec = r["interaction"]["recommendation"]
    assert rec["model"] and len(calls) == 1
    assert rec["defaults"] == {"goal": "提升力量", "equipment": ["徒手"],
                                "nutrition_goal": "均衡搭配", "taste": "口味清淡"}
    assert set(rec["pending"]) == {"injury_status", "restrictions"}
    done = tap(client, r, {"injury_status": "无伤痛", "restrictions": ["无过敏、无忌口"]})
    assert len(calls) == len(payloads) == 1 and payloads[0]["allowed_equipment"] == []
    assert done["workflow"]["sources"]["goal"] == "model"
    assert done["draft_plan"]["constraints"]["goal"] == "提升力量"
    assert not done["nutrition_workflow"]["collected"].get("age")


def test_intake_timeout_retains_manual_overrides_and_state(client, monkeypatch):
    async def timeout(*args):
        raise providers.BailianError("unavailable")
    monkeypatch.setattr(providers, "recommend_intake", timeout)
    r = assisted(client, "帮我拟一份训练计划", provider="bailian")
    assert r["workflow"]["recommendation"]["mode"] == "unavailable"
    assert not r["interaction"]["recommendation"]["model"]
    assert not r["draft_plan"]
    saved = client.get("/api/state").json()["profile"]
    assert client.put("/api/profile", json={**saved, "injury_status": "现在膝盖疼"}).is_success
    tap(client, r, {"injury_status": "无伤痛"}, expected=422)
    assert client.get("/api/state").json()["active_plan"] is None


def test_uncertain_limits_and_invalid_values_cannot_be_skipped(client):
    r = assisted(client, "无伤痛，可能15分钟也可能30分钟，帮我安排训练计划")
    assert r["interaction"]["recommendation"]["pending"] == ["available_minutes"]
    tap(client, r, {}, expected=422)
    assert tap(client, r, {"available_minutes": 15})["draft_plan"]["total_minutes"] <= 15
    r = assisted(client, "制定饮食计划，15岁")
    assert "age" in r["interaction"]["recommendation"]["pending"]
    tap(client, r, {"restrictions": ["无过敏、无忌口"]}, expected=422)

def test_repeated_equipment_question_is_solved_inside_agent(client, monkeypatch):
    calls = []
    async def generate(payload):
        calls.append(payload)
        return {"answer": "请告诉我有哪些可用器材？", "plan": None}
    async def recommend(*args):
        return {"approach": "恢复动作熟悉度"}
    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "recommend_intake", recommend)
    monkeypatch.setattr(providers, "rag_embedder", lambda: None)
    start = assisted(client, RETURN, provider="bailian")
    done = tap(client, start, {"injury_status": "无伤痛"})
    assert len(calls) == 2 and "validation_feedback" in calls[1]
    assert done["draft_plan"] and not done.get("interaction")
    assert "请告诉" not in done["answer"]
    assert client.get("/api/state").json()["active_plan"] is None


def test_intake_model_is_metered_and_constrained(monkeypatch):
    import asyncio
    import json
    import httpx

    requests = []
    result = {"goal": "提升力量"}
    async def respond(self, url, **kwargs):
        requests.append(kwargs["json"])
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}],
                                        "usage": {"prompt_tokens": 20, "completion_tokens": 9, "total_tokens": 29}})
    monkeypatch.setattr(providers, "_bailian_settings", lambda: dict(
        key="test", base_url="https://example.invalid", intent_model="test-model", timeout=5))
    monkeypatch.setattr(httpx.AsyncClient, "post", respond)
    class Accounting:
        counter = 0
        def model_budget(self, user_limit, site_limit, *, reserve):
            self.counter += int(reserve)
            return True
    usage = Accounting()
    def run():
        return asyncio.run(providers.recommend_intake({"request": "希望更有劲些"}, {"goal": ["提升力量", "保持体能"]}))
    with providers.model_budget(usage, 5, 20), providers.capture_usage() as ledger:
        assert run() == result
        result["injury_status"] = "无伤痛"
        with pytest.raises(providers.BailianError):
            run()
    assert requests[0]["response_format"]["json_schema"]["strict"]
    assert len(ledger) == usage.counter == 2
    assert all(item["total_tokens"] == 29 and item["stage"] == "intake_model" for item in ledger)
    assert [entry["status"] for entry in ledger] == ["ok", "error"]


def test_embedded_inventory_is_a_bounded_fact_and_refusal_is_not_a_goal(client):
    r = assisted(client, RETURN + "，没有伤痛，健身房的常用器械都有")
    assert r["draft_plan"] and not r.get("interaction")
    assert set(r["draft_plan"]["temporary_equipment"]) == set(GYM_KIT)
    assert "55kg" not in str(r["draft_plan"])
    new = assisted(client, "重新制定训练计划，必须用哑铃，家里不确定有没有哑铃，无伤痛")
    assert not new["draft_plan"]
    assert "equipment" in new["interaction"]["recommendation"]["pending"]
    tap(client, new, {}, expected=422)


def test_record_only_uses_the_reported_fields(client):
    r = assisted(client, "帮我记录训练，今天练了半小时，难度六")
    assert r["tool_action"]["minutes"] == 30 and r["tool_action"]["difficulty"] == 6
    assert r["card_answer"] == ""
    assert not client.get("/api/state").json()["sessions"]

def test_user_can_correct_a_prefilled_draft_without_retyping_or_activating_it(client):
    before = client.get("/api/state").json()["profile"]
    first = assisted(client, RETURN + "，无伤痛")
    assert first["draft_plan"] and "interaction" not in first
    initial = first["adjustment"]["initial"]
    assert initial == {"equipment": ["徒手"], "available_minutes": 30}
    def edit(source, values):
        return client.post(f'/api/chat/{source["run_id"]}/select', json={"values": values, "adjust": True})
    change = {"equipment": ["哑铃"], "available_minutes": 15}
    assert edit(first, initial).status_code == 422
    assert edit(first, {**change, "injury_status": "无伤痛"}).status_code == 422
    result = edit(first, change)
    assert result.is_success, result.text
    done = result.json()
    assert done["continuation_of"] == first["run_id"] and done["display_message"] == first["message"]
    assert done["adjustment"]["initial"] == change
    assert done["draft_plan"]["revision_of"] == first["draft_plan"]["id"]
    assert done["draft_plan"]["total_minutes"] == 15 and "55kg" not in str(done["draft_plan"])
    assert done["workflow"]["return_context"]["historical_load"] == "55kg"
    assert not client.get("/api/state").json()["active_plan"]
    assert edit(first, change).status_code == 409
    def confirm(run):
        return client.post(f'/api/plans/{run["draft_plan"]["id"]}/confirm', json={"expected_version": 0})
    assert confirm(first).status_code == 409
    assert confirm(done).is_success
    assert edit(done, initial).status_code == 409
    assert client.get("/api/state").json()["profile"] == before

def test_personal_menu_accepts_spoken_facts_instead_of_requesting_a_form(client):
    r = assisted(client, "帮我制定个性化饮食计划，身高一米七五，体重130斤，二十八岁，"
                         "上班一直坐着，想增肌，平时吃得清淡，不吃花生")
    assert r["workflow"]["status"] == "ready" and not r.get("interaction")
    data = r["workflow"]["collected"]
    assert (data["height_cm"], data["weight_kg"], data["age"], data["activity"]) == (175, 65, 28, "久坐办公")
    assert not r["workflow"].get("general_menu")
    assert client.get("/api/state").json()["profile"]["weight_kg"] is None


def test_return_history_never_supplies_body_weight_and_cannot_hide_missing_age(client):
    r = assisted(client, "帮我制定个性化饮食计划，之前卧推55kg，身高1.75米，久坐，不吃鱼")
    rec = r["interaction"]["recommendation"]
    assert "age" in rec["pending"] and "weight_kg" in rec["pending"]
    assert r["workflow"]["collected"]["height_cm"] == 175
    assert not r["workflow"]["collected"].get("weight_kg")


def test_cancel_while_selection_generates_invalidates_results(client, monkeypatch):
    start = assisted(client, RETURN)
    entered, release = Event(), Event()
    real = agent.generate_demo
    def gated(payload):
        if payload["intent"] == "plan_create":
            entered.set()
            assert release.wait(12)
        return real(payload)
    monkeypatch.setattr(agent, "generate_demo", gated)
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(tap, client, start, {"injury_status": "无伤痛"}, expected=409)
        try:
            assert entered.wait(12)
            with TestClient(main.app, cookies=client.cookies) as other:
                cancel = ask(other, "取消本次计划")
                assert cancel["intent"] == "cancel_draft"
        finally:
            release.set()
        pending.result()
    state = client.get("/api/state").json()
    assert not state["active_plan"] and not any(r["draft_plan"] for r in state["runs"])

def test_standalone_rule_is_a_local_decision_not_another_chat(client):
    r = assisted(client, "以后工作日训练最多半小时，周末不限")
    assert r["interaction"]["type"] == "rule" and not r["other_answer"]
    submit(client, r, {"choice": "采用计划"}, expected=422)
    cancel = submit(client, r, {"choice": "放弃修改"})
    assert cancel["tasks"] == [{"kind": "rule", "status": "cancelled"}]
    assert not cancel.get("pending_rule")
    submit(client, r, {"choice": "确认保存规则"}, expected=409)
    r = assisted(client, "以后工作日训练最多半小时，周末不限")
    done = submit(client, r, {"choice": "确认保存规则"})
    assert done["tasks"] == [{"kind": "rule", "status": "confirmed"}]
    assert done["display_message"] == r["message"] and not done.get("interaction")
    assert "30 分钟" in ask(client, "我的规则有哪些")["answer"]


def test_uncertainty_and_quoted_negative_do_not_attest_to_health(client):
    for text in ("重新制定训练计划，我不确定有没有伤痛", "帮我安排训练计划，如果没有伤痛"):
        response = assisted(client, text)
        assert not response["draft_plan"]
        if response["intent"] != "safety":
            assert "injury_status" in response["interaction"]["recommendation"]["pending"]


def test_selected_facts_replace_preview_in_generation_context(client, monkeypatch):
    async def recommend(*args):
        return {"approach": "恢复动作熟悉度"}
    payloads = []
    async def generate(payload):
        payloads.append(payload)
        return agent.generate_demo(payload)
    monkeypatch.setattr(providers, "recommend_intake", recommend)
    monkeypatch.setattr(providers, "generate_bailian", generate)
    monkeypatch.setattr(providers, "rag_embedder", lambda: None)
    r = assisted(client, RETURN, provider="bailian")
    assert r["interaction"]["recommendation"]["defaults"]["equipment"] == ["徒手"]
    done = tap(client, r, {"injury_status": "无伤痛", "equipment": ["杠铃"]})
    assert done["draft_plan"]
    payload = payloads[0]
    assert payload["workflow"]["collected"]["equipment"] == "杠铃"
    assert payload["allowed_equipment"] == ["杠铃"]
    assert "recommendation" not in payload["workflow"]
    assert payload["history"] == []
    assert done["workflow"]["recommendation"]["pending"] == []
