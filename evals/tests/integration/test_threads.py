"""Threaded clients keep a private transcript and only ask about material conflicts."""
import json

import pytest
from fastapi.testclient import TestClient

from backend.app import agent, main, providers
from backend.app.intent import IntentResult
from backend.app.store import Store
from backend.app.threads import PAGE, RECENT


@pytest.fixture
def client(monkeypatch):
    async def context(path, owner, sport, steps, parent):
        db = Store(path, user_id=owner)
        return dict(profile=db.profile(sport), sessions=db.sessions(), active_plan=db.active_plan(sport))
    monkeypatch.setattr(agent, "read_context", context)
    monkeypatch.setenv("SPORT_AGENT_CHAT_RPM", "150")
    main._auth_attempts.clear()
    main._chat_attempts.clear()
    with TestClient(main.app) as c:
        assert c.post("/api/auth/register", json={"username": "thread-user", "password": "offline-only-456"}).is_success
        yield c


def state(c, thread="latest", mode="rag"):
    res = c.get("/api/state", params={"thread_id": thread, "knowledge_mode": mode})
    assert res.is_success, res.text
    return res.json()


def ask(c, text, thread="new", provider="demo", **more):
    r = c.post("/api/chat", json={"message": text, "thread_id": thread, "auto_prepare": True,
                                   "provider": provider, **more})
    assert r.is_success, r.text
    return r.json()


def select(c, run, choice="无伤痛"):
    return c.post("/api/chat/" + run["run_id"] + "/select", json={
        "values": {"injury_status": choice}, "knowledge_mode": "rag", "quick": True})


def test_open_request_cannot_become_review_or_plan_even_with_bad_router(client, monkeypatch):
    async def bad_classifier(*a, **kw):
        return IntentResult("progress_review", capabilities=["trend"], confidence=.99, method="model")
    monkeypatch.setattr(agent, "classify_intent", bad_classifier)
    t = state(client)["thread_id"]
    for text in ["你是流式输出嘛", "输出比较多的字，让我看一下你流式输出的效果", "输出比较多的字",
                 "今天有点累，想聊聊天", "我觉得健身特别有意思", "能讲个故事吗？", "你好", "再说得详细点", "我只有一个问题",
                 "安排一个故事", "你有什么安排", "你喜欢吃什么", "上次聊的你还记得吗"]:
        r = ask(client, text, t)
        assert r["answer"] and "评分" not in r["answer"] and "interaction" not in r
        assert not r["draft_plan"] and not r.get("tool_results") and not r["workflow"]
        if text.startswith("输出"):
            assert len(r["answer"]) > 240 and "## " in r["answer"]
    real = ask(client, "看这周的训练趋势", t)
    assert any(i["name"] == "get_training_trend" for i in real["tool_results"])
    assert not state(client, t)["active_plan"]


def test_compaction_after_four_complete_turns_and_private_model_context(client, monkeypatch):
    seen = []
    async def model(payload):
        seen.append(payload)
        return {"answer": "## 回应\n\n" + payload["message"], "plan": {"title": "拒绝执行"}}
    monkeypatch.setattr(providers, "generate_bailian", model)
    first = ask(client, "开场代号叫蓝莓", provider="bailian")
    a = first["thread_id"]
    b = ask(client, "另一个故事关于柠檬", provider="bailian")["thread_id"]
    assert a != b and not seen[-1]["history"]
    for i in range(2, 6):
        r = ask(client, f"写一段小故事，章节{i}", a, provider="bailian")
        assert not r["draft_plan"]
    assert not seen[-1]["earlier_turns"] and len(seen[-1]["history"]) == RECENT
    user = state(client, a)["user"]["id"]
    recovered = Store(user_id=user).in_thread(a)
    assert len(recovered.thread_digest("fitness", "rag")) == 1
    ask(client, "最开始我说了什么", a, provider="bailian")
    data = seen[-1]
    assert "蓝莓" in data["earlier_turns"][0]["request"] and "柠檬" not in str(data)
    assert len(data["history"]) == RECENT and data["history"][0]["message"].endswith("2")
    assert not {"profile", "sessions", "active_plan"} & data.keys()
    assert "earlier_turns" not in str(state(client, a))
    assert len(state(client, a)["runs"]) == 6
    assert "蓝莓" not in str(state(client, b)["runs"])
    assert state(client, a, "wiki")["threads"] == []
    assert client.patch("/api/threads/"+a, json={"title": "我的故事"}).is_success
    assert state(client, a)["threads"][0]["title"] == "我的故事"
    assert not state(client, "new")["runs"]
    assert client.put("/api/profile/sport", json={"sport": "basketball"}).is_success
    assert not state(client, a)["runs"] and not state(client, a)["threads"]
    assert client.patch("/api/threads/"+a, json={"title":"跨专项"}).status_code == 404
    with TestClient(main.app) as other:
        assert other.post("/api/auth/register", json={"username":"other-thread","password":"offline-only-other"}).is_success
        assert not state(other, a)["runs"]
        assert other.patch("/api/threads/"+a, json={"title":"另一个人"}).status_code == 404
        assert other.get(f"/api/threads/{a}/messages", params={"before":first["run_id"]}).status_code == 404
        assert "蓝莓" not in ask(other, "第一句说了什么", a)["answer"]


def test_complete_log_is_pageable_and_summary_is_bounded(client):
    info = state(client)
    db = Store(user_id=info["user"]["id"]).in_thread(info["thread_id"])
    for n in range(PAGE+7):
        db.save_run({"run_id":f"id{n}", "message":"暗号是蓝鲸" if n == 6 else "第"+str(n)+"条", "answer":"正文"*400, "sport":"fitness",
                     "intent":"sport_qa", "knowledge_mode":"rag", "evidence":[]})
    page = state(client)
    assert len(page["runs"]) == PAGE and page["has_older"]
    older = client.get("/api/threads/"+db.thread_id+"/messages",
                       params={"before":page["runs"][-1]["run_id"]}).json()
    assert len(older["runs"]) == 7 and not older["has_older"]
    assert older["runs"][-1]["message"] == "第0条"
    assert len(older["runs"][-1]["answer"]) == 800
    summary = db.thread_digest("fitness","rag")
    assert len(summary) <= 12 and summary[0]["request"] == "第0条"
    assert len(summary[0]["reply"]) <= 112
    assert "蓝鲸" not in str(summary)
    assert "蓝鲸" in str(db.thread_digest("fitness", "rag", "还记得我之前的暗号吗"))
    assert "蓝鲸" not in str(db.in_thread("new").thread_digest("fitness", "rag", "还记得我的暗号吗"))


@pytest.mark.parametrize("sport", ["fitness","basketball","badminton"])
def test_silent_default_never_asserts_or_saves_health(client, sport):
    client.put("/api/profile/sport", json={"sport":sport})
    r = ask(client, "帮我安排下次训练计划")
    assert r["draft_plan"] and "interaction" not in r
    assert not r["workflow"]["collected"].get("injury_status")
    assert not r["draft_plan"]["constraints"].get("injury_status")
    assert not state(client)["profile"]["injury_status"] and not state(client)["active_plan"]
    copy = ask(client, "确认采用这份计划")
    assert not copy.get("applied_plan_id") and not state(client)["active_plan"]


def test_only_material_exceptions_need_an_answer_and_do_not_cross_threads(client):
    p = state(client)["profile"]
    p["injury_status"] = "上周感冒生病，停练了"
    assert client.put("/api/profile", json=p).is_success
    source = ask(client, "重新给我制定训练计划")
    a = source["thread_id"]
    assert source["interaction"]["recommendation"]["pending"] == ["injury_status"]
    b = ask(client, "你好")["thread_id"]
    assert select(client, source).is_success
    assert select(client, source).status_code == 409
    assert state(client, a)["runs"][0]["draft_plan"]
    assert ask(client, "重新安排训练计划", a)["draft_plan"]
    again = ask(client, "安排训练计划", b)
    assert again["interaction"] and not again["draft_plan"]
    refused = select(client, again, "有伤痛或医嘱限制").json()
    assert refused["intent"] == "safety" and not refused["draft_plan"]
    assert state(client)["profile"]["injury_status"] == p["injury_status"]
    assert not state(client)["active_plan"]


def test_current_symptoms_have_priority_even_when_user_wants_long_answer(client):
    t = ask(client,"我发烧了，想做训练计划，多写一点")["thread_id"]
    r = state(client,t)["runs"][0]
    assert r["intent"] == "safety" and not r["draft_plan"]
    for _ in range(5):
        ask(client, "你好", t)
    follow = ask(client,"下一次训练帮我安排一下训练计划",t)
    assert follow["interaction"]["recommendation"]["pending"] == ["injury_status"]
    assert not follow["draft_plan"]
    assert ask(client, "我膝盖疼，但想继续练", t)["intent"] == "safety"
    assert select(client, follow).status_code == 409


def test_general_meal_respects_saved_exclusions_and_personal_menu_requests_facts(client):
    first = ask(client, "我想要一份饮食计划和训练计划")
    assert first["draft_plan"] and "interaction" not in first
    assert len([t for t in first["tool_results"] if t["name"] == "suggest_training_meal"]) == 3
    assert not state(client)["profile"]["restrictions"]
    custom = ask(client, "个性化饮食计划，精确估算热量")
    assert "height_cm" in custom["interaction"]["recommendation"]["pending"]
    p = state(client)["profile"]
    p["restrictions"] = "鸡蛋过敏"
    client.put("/api/profile",json=p).raise_for_status()
    meals = ask(client, "制定饮食计划")
    rows = [i for i in meals["tool_results"] if i["name"]=="suggest_training_meal"]
    assert len(rows) == 3 and all("蛋" in str(i["arguments"]["exclusions"]) for i in rows)


def test_stream_uses_same_markup_and_no_untrusted_actions(client, monkeypatch):
    from backend.app.streaming import current
    async def model(payload):
        stream = current.get()
        assert payload["answer_style"] == "dialogue"
        for text in ("## 标题", "## 标题\n\n**加粗**", "## 标题\n\n**加粗**和列表"):
            stream.preview(json.dumps({"answer":text},ensure_ascii=False), [])
        return {"answer":text, "plan":None}
    monkeypatch.setattr(providers, "generate_bailian", model)
    s = client.post("/api/chat/stream", json={"message":"输出比较多的字","thread_id":"new","auto_prepare":True})
    assert s.is_success
    frames = [r.splitlines() for r in s.text.split("\n\n") if r.startswith("event: ")]
    data = [(lines[0][7:], json.loads(lines[1][6:])) for lines in frames]
    deltas = [d["text"] for k,d in data if k=="delta"]
    assert len(deltas)>1 and data[-1][0]=="done"
    assert "".join(deltas) == data[-1][1]["answer"]
    assert not data[-1][1].get("interaction")


def test_feedback_or_changed_health_invalidates_older_plan_and_requires_one_check(client):
    original = ask(client, "制定训练计划")
    t = original["thread_id"]
    plan = original["draft_plan"]
    client.post("/api/sessions", json={"minutes":20, "difficulty":6, "pain":"discomfort",
                                       "idempotency_key":"thread-guard-01"}).raise_for_status()
    assert client.post("/api/plans/"+plan["id"]+"/confirm", json={"expected_version":0}).status_code == 409
    prompt = ask(client, "重新制定一个训练计划", t)
    assert not prompt["draft_plan"] and prompt["interaction"]["recommendation"]["pending"] == ["injury_status"]
    checked = select(client, prompt).json()
    assert checked["draft_plan"]
    p = state(client, t)["profile"]
    p["injury_status"] = "有医嘱限制"
    client.put("/api/profile",json=p).raise_for_status()
    updated = checked["draft_plan"]
    assert client.post("/api/plans/"+updated["id"]+"/confirm", json={"expected_version":0}).status_code == 409
    assert not state(client, t)["active_plan"]


def test_changing_topic_cannot_hide_symptoms_or_approve_an_old_draft(client):
    r = ask(client,"给我一个训练计划")
    t = r["thread_id"]
    plan = r["draft_plan"]
    assert ask(client,"我发烧了",t)["intent"] == "safety"
    assert client.post("/api/plans/"+plan["id"]+"/confirm", json={"expected_version":0}).status_code == 409
    assert not state(client, t)["active_plan"]


def test_legacy_messages_are_preserved_but_never_injected_into_new_threads(client):
    old = client.post("/api/chat",json={"provider":"demo","message":"你好"}).json()
    prior = state(client)
    assert prior["thread_id"] == "legacy" and prior["runs"][0]["run_id"] == old["run_id"]
    new = ask(client, "你还记得我的第一句话吗？")
    assert len(state(client,new["thread_id"])["runs"]) == 1
    assert client.get("/api/state").json()["runs"][0]["run_id"] == old["run_id"]
    assert client.get("/api/state?thread_id=unknown").status_code == 422
    assert client.post("/api/chat", json={"message":"hi","thread_id":"not-a-thread"}).status_code == 422


def test_executor_repeated_health_question_cannot_block_low_risk_draft(client, monkeypatch):
    calls = []
    async def retry(payload):
        calls.append(payload["workflow"])
        return {"answer":"请问你有没有伤病？","plan":None}
    async def suggest(*args):
        return {}
    monkeypatch.setattr(providers, "recommend_intake", suggest)
    monkeypatch.setattr(providers, "generate_bailian", retry)
    monkeypatch.setattr(providers, "rag_embedder", lambda: None)
    reply = ask(client, "帮我制定训练计划", provider="bailian")
    assert len(calls) == 2 and calls[0].get("conservative")
    assert reply["draft_plan"] and "interaction" not in reply and not state(client)["active_plan"]
    assert not state(client)["profile"]["injury_status"]


def test_ancient_confirmation_does_not_erase_new_history(client):
    t = state(client)["thread_id"]
    first = ask(client, "安排一个训练计划",t)
    second = ask(client, "帮我制定一次训练计划","new")
    assert second["thread_id"] != t
    chosen = ask(client,"确认采用这份计划",t,reply_to=first["run_id"])
    assert chosen["applied_plan_id"] == first["draft_plan"]["id"]
    assert not ask(client,"确认采用这份计划",second["thread_id"],reply_to=second["run_id"]).get("applied_plan_id")
    assert state(client,t)["active_plan"]["id"] == first["draft_plan"]["id"]


@pytest.mark.parametrize("message", ["帮我准备训练计划和饮食计划", "给我一个训练和饮食计划",
                                     "请帮我做一周训练计划，搭配饮食计划", "训练和饮食都帮我安排一下"])
def test_two_deliverables_share_a_single_request(client, message):
    r = ask(client, message)
    assert r["draft_plan"] and not r.get("interaction")
    assert len([t for t in r["tool_results"] if t["name"] == "suggest_training_meal"]) == 3
    assert not state(client)["active_plan"]


@pytest.mark.parametrize("message", ["训练计划和饮食计划有什么区别", "想问下训练计划通常怎么安排", "如何制定饮食计划"])
def test_asking_about_the_concept_does_not_issue_a_plan(client, message):
    r = ask(client, message)
    assert r["answer"] and not r.get("workflow") and not r["draft_plan"]
    assert not r.get("interaction") and not r["tool_results"]


def test_negative_statement_is_not_a_request_for_personal_data(client):
    for text in ["我最近没什么目标", "我平时没啥时间，想先聊聊", "我没有什么方向"]:
        r = ask(client, text)
        assert not any(t["kind"] == "profile" for t in r["tasks"])
        assert r["answer"] and not r["workflow"] and not r.get("interaction")
    for text in ["我的训练目标是什么", "我的档案里有没有什么忌口"]:
        assert any(t["kind"] == "profile" for t in ask(client, text)["tasks"])


def test_creative_request_after_declining_a_plan_keeps_its_real_topic(client, monkeypatch):
    received = []
    async def model(data):
        received.append(data)
        return {"answer":"小故事", "plan":None}
    monkeypatch.setattr(providers, "generate_bailian", model)
    t = ask(client, "给我安排一个训练计划")["thread_id"]
    for q in ["不需要训练计划，给我讲个故事吧", "今天不想训练，给我点鼓励", "再多写一些"]:
        r = ask(client, q, t, provider="bailian")
        assert r["answer"] == "小故事" and not r["draft_plan"] and not r["tool_results"]
        assert received[-1]["answer_style"] == "dialogue" and "profile" not in received[-1]
    assert ask(client, "我生病了，请给我点鼓励", t)["intent"] == "safety"


def test_unrelated_progress_does_not_read_a_training_score(client):
    for q in ["我最近心情没什么变化", "这周工作表现一般", "我最近生活变化挺大的", "你会打羽毛球吗"]:
        r = ask(client, q)
        assert r["answer"] and not r["tool_results"] and not r["evidence"]
        assert not r.get("interaction") and not r["draft_plan"]
    for q in ["我这周训练表现怎么样", "我最近心情不好，帮我查查训练趋势"]:
        assert any(tool["name"] == "get_training_trend" for tool in ask(client,q)["tool_results"])


@pytest.mark.parametrize("message", ["请记录今天训练25分钟，难度6", "帮我记录训练，今天训练25分钟，难度6",
                                    "今天训练25分钟，难度6，请帮我记录"])
def test_record_duration_does_not_request_a_second_session(client, message):
    r = ask(client, message)
    assert r["tool_action"]["minutes"] == 25 and r["tool_action"]["difficulty"] == 6
    assert r["tool_action"]["status"] == "pending"
    assert not r["draft_plan"] and not r["workflow"] and not r.get("interaction")
    assert not r["tool_results"] and not state(client)["sessions"]


def test_completed_session_and_future_adjustment_keep_distinct_durations(client):
    facts = ask(client, "今天训练25分钟，难度6")
    assert not facts.get("tool_action") and not facts["draft_plan"]
    r = ask(client, "帮我记录今天训练25分钟，难度6，顺便把下次训练改成15分钟")
    assert r["tool_action"]["minutes"] == 25 and r["draft_plan"]["total_minutes"] == 15
    assert not state(client)["sessions"] and not state(client)["active_plan"]
