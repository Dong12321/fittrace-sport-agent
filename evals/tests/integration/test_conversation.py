"""Business acceptance for the conversational entry point. Real storage, local demo."""
import asyncio

import pytest

from backend.app import agent, function_tools
from backend.app.models import SessionRequest
from backend.app.store import Store


@pytest.fixture
def user(tmp_path, monkeypatch):
    # In-process equivalent of the three scoped MCP reads. The HTTP tests also exercise stdio.
    async def context(path, owner, sport, steps, parent):
        db = Store(path, user_id=owner)
        return dict(profile=db.profile(sport), sessions=db.sessions(), active_plan=db.active_plan(sport))

    monkeypatch.setattr(agent, "read_context", context)
    db = Store(tmp_path / "chat.db", user_id="owner")
    db.save_profile({**db.profile(), "goal": "提升力量", "equipment": "哑铃、卧推凳",
                     "available_minutes": 45, "injury_status": "无伤痛", "restrictions": "不吃鱼"})
    db.record_session(SessionRequest(idempotency_key="first-entry", minutes=35, difficulty=6,
        exercises=[{"name": "哑铃卧推", "sets": [{"weight_kg": 20, "reps": 8}] * 3}]))
    return db


def ask(db, message, **kwargs):
    return asyncio.run(agent.run_chat(db, message, "demo", live_external=False, **kwargs))


def meal(run):
    return next(t for t in run["tool_results"] if t["name"] == "suggest_training_meal")


@pytest.mark.parametrize("text,expected", [
    ("我档案里写的目标是什么？", "提升力量"), ("我平时有啥器材来着？", "哑铃"),
    ("上次我练了啥？", "哑铃卧推"), ("卧推上次做了几组？", "3 组"),
    ("上回练了多久来着", "35 分钟"), ("我的忌口是啥", "不吃鱼"),
])
def test_people_can_ask_for_their_own_facts(user, text, expected):
    r = ask(user, text)
    assert expected in r["answer"] and not r["evidence"]
    assert not r["draft_plan"] and not r.get("tool_action") and len(user.sessions()) == 1


def test_two_requests_and_followups_keep_independent_conditions(user):
    before = user.profile()
    first = ask(user, "照上回的来，今天只有二十分钟，练完吃啥也给我搭一下。")
    draft = first["draft_plan"]
    assert draft["total_minutes"] <= 20 and "卧推" in str(draft["blocks"])
    assert meal(first)["result"]["status"] == "ok" and "鱼" not in str(meal(first)["result"]["groups"])
    assert "晚餐" in first["answer"] and not user.active_plan()
    second = ask(user, "别放米饭，换一个")
    assert not second["draft_plan"] and user.is_pending_draft(draft["id"], "fitness")
    assert "米饭" not in str(meal(second)["result"]["groups"])
    assert "鱼" not in str(meal(second)["result"]["groups"])
    assert "提升力量" in ask(user, "我的目标是什么？")["answer"]
    revised = ask(user, "那就一刻钟吧，其他不变")
    assert revised["draft_plan"]["revision_of"] == draft["id"]
    assert revised["draft_plan"]["total_minutes"] == 15
    assert "卧推" in str(revised["draft_plan"]["blocks"])
    assert "米饭" not in str(meal(ask(user, "晚餐再去掉鸡胸肉"))["result"]["groups"])
    assert user.profile() == before and not user.active_plan() and len(user.sessions()) == 1


def test_missing_information_does_not_block_the_other_task(user):
    user.save_profile({**user.profile(), "injury_status": ""})
    r = ask(user, "帮我安排20分钟徒手训练，顺便搭配今晚的晚餐")
    assert r["workflow"]["missing"] == ["injury_status"] and not r["draft_plan"]
    assert meal(r)["result"]["status"] == "ok"
    assert "鱼" not in str(meal(ask(user, "主食换一个"))["result"]["groups"])
    draft = ask(user, "无伤痛")["draft_plan"]
    assert draft["total_minutes"] == 20 and draft["constraints"]["equipment"] == "徒手"


def test_meal_corrections_are_local_and_do_not_leak_into_next_meal(user):
    first = ask(user, "晚上吃点啥？")
    assert meal(first)["result"]["meal"] == "dinner"
    replacement = meal(ask(user, "别放米饭，换一个"))
    assert "米饭" not in str(replacement["result"]["groups"])
    assert replacement["result"]["groups"][1:] == meal(first)["result"]["groups"][1:]
    assert "米饭" in str(meal(ask(user, "重新搭配明天的午餐"))["result"]["groups"])
    assert "米饭" not in user.profile()["restrictions"]


def test_clear_confirmation_does_not_mean_a_new_plan(user):
    draft = ask(user, "帮我安排20分钟徒手训练")["draft_plan"]
    assert "草稿" in ask(user, "能看看刚才的草稿吗")["answer"]
    ask(user, "好的")
    assert not user.active_plan()
    ask(user, "确认采用这份计划")
    assert user.active_plan()["id"] == draft["id"]
    ask(user, "确认采用这份计划")
    assert user.active_plan()["version"] == 1
    assert "20 分钟" in ask(user, "我现在的计划是啥")["answer"]


def test_independent_outcomes_on_failure(user, monkeypatch):
    original = function_tools._call_tool

    async def offline(action, *args, **kwargs):
        if action == "meal":
            raise TimeoutError
        return await original(action, *args, **kwargs)

    monkeypatch.setattr(function_tools, "_call_tool", offline)
    r = ask(user, "帮我安排20分钟徒手训练，顺便搭配一顿晚餐")
    assert r["draft_plan"] and not user.active_plan()
    assert "晚餐" in r["answer"] and "失败" in r["answer"] and "已搭配" not in r["answer"]
    assert {t["kind"]: t["status"] for t in r["tasks"]} == {"plan": "draft", "meal": "failed"}


def test_no_invented_results_or_cross_user_access(user):
    other = Store(user.path, user_id="other")
    r = ask(other, "查一下我的训练档案，还有上次我练了啥")
    assert "没有" in r["answer"] and "提升力量" not in r["answer"] and "卧推" not in r["answer"]
    assert not r["draft_plan"] and not r.get("tool_action")
    assert not ask(user, "卧推怎么做，别给我安排训练计划")["draft_plan"]
    assert not ask(user, "我膝盖疼，帮我定个训练计划，顺便看看晚饭吃啥")["draft_plan"]
    assert not user.active_plan()


def test_natural_followup_stays_with_last_workout(user):
    assert "35 分钟" in ask(user, "最近练得怎么样")["answer"]
    assert "卧推" in ask(user, "上次我练了啥")["answer"]
    assert "3 组" in ask(user, "做了几组呢")["answer"]
    assert "20 公斤" in ask(user, "重量呢")["answer"]
    assert "35 分钟" in ask(user, "这周练了几次")["answer"]
    assert not ask(user, "只查档案，不要安排任何训练")["draft_plan"]


def test_several_clauses_can_edit_two_things(user):
    r = ask(user, "我只有20分钟，在家一个人，帮我安排一下，顺便推荐晚饭吃什么")
    assert r["draft_plan"]["total_minutes"] == 20
    assert meal(r)["result"]["meal"] == "dinner"
    r = ask(user, "训练只要一刻钟，主食换一下")
    assert r["draft_plan"]["total_minutes"] == 15
    assert "米饭" not in str(meal(r)["result"]["groups"])
    r = ask(user, "换成豆腐")
    assert "豆腐" in r["answer"] and "米饭" not in r["answer"]
    assert not r["draft_plan"]
    r = ask(user, "换成鱼")
    assert r["tasks"][0]["status"] == "blocked" and "忌口" in r["answer"]
    assert not user.active_plan()


def test_reply_mutations_are_scoped_stale_safe_and_keep_training_separate(user):
    first = ask(user, "安排20分钟徒手训练")
    second = ask(user, "改成一刻钟")
    ask(user, "确认采用这份计划", reply_to=first["run_id"])
    assert not user.active_plan()
    ask(user, "确认采用这份计划", knowledge_mode="wiki")
    assert not user.active_plan()
    other = Store(user.path, user_id="other")
    assert "没有" in ask(other, "确认采用这份计划")["answer"] and not other.active_plan()
    assert second["draft_plan"]["revision_of"] == first["draft_plan"]["id"]
    ask(user, "确认采用这份计划吗？")
    assert not user.active_plan()


def test_record_and_plan_use_different_durations_and_explicit_confirmations(user, monkeypatch):
    from backend.app import chat_actions

    async def write(path, owner, run_id, values):
        return {"run": Store(path, user_id=owner).resolve_training_tool(run_id, "confirm", values)}

    monkeypatch.setattr(chat_actions, "execute_confirmed_record", write)
    initial = ask(user, "帮我记录今天练了三十分钟，顺便把下次训练改成15分钟")
    assert initial["draft_plan"]["total_minutes"] == 15 and initial["tool_action"]["minutes"] == 30
    assert "难度" in initial["answer"] and "练了几分钟" not in initial["answer"]
    assert "6/10" in ask(user, "难度六")["answer"]
    assert "状态不错" in ask(user, "备注状态不错")["answer"]
    ask(user, "好的")
    assert len(user.sessions()) == 1 and not user.active_plan()
    r = ask(user, "确认保存训练记录")
    assert "已记录" in r["answer"]
    assert user.sessions()[0]["minutes"] == 30 and user.sessions()[0]["notes"] == "状态不错"
    assert not user.active_plan()
    ask(user, "确认保存训练记录")
    assert len(user.sessions()) == 2
    ask(user, "确认采用这份计划")
    assert user.active_plan()["id"] == initial["draft_plan"]["id"]
    assert "15 分钟" in user.run(initial["run_id"])["answer"]


def test_failure_to_confirm_or_negative_reply_does_not_log_training(user, monkeypatch):
    from backend.app import chat_actions

    async def timeout(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(chat_actions, "execute_confirmed_record", timeout)
    r = ask(user, "帮我记录练了半小时，难度7")
    assert r["tool_action"]["minutes"] == 30
    blocked = ask(user, "确认保存训练记录")
    assert "未收到" in blocked["answer"] and "已记录" not in blocked["answer"]
    assert user.run(r["run_id"])["tool_action"]["status"] == "pending"
    assert ask(user, "取消记录")["record_reply_to"] == r["run_id"]
    assert user.run(r["run_id"])["tool_action"]["status"] == "cancelled"
    ask(user, "确认保存训练记录")
    assert len(user.sessions()) == 1


def test_trend_and_video_and_personal_facts(user, monkeypatch):
    calls = []

    async def get_trend(path, user_id, sport, name, args):
        calls.append((user_id, sport, args))
        return {"status": "ok", "metric": "weight_kg", "label": args["exercise"], "days": args["days"],
                "points": [{"weight_kg": 18}, {"weight_kg": 20}]}

    monkeypatch.setattr(function_tools, "call_local_tool", get_trend)
    r = ask(user, "我的训练目标是什么，顺便看看我最近十四天的卧推趋势，再帮我找个卧推视频")
    assert {t["kind"] for t in r["tasks"]} == {"profile", "trend", "video"}
    assert "提升力量" in r["answer"] and "18 公斤" in r["answer"] and "没有联网" in r["answer"]
    assert calls == [("owner", "fitness", {"exercise": "卧推", "days": 14})]
    assert "近 7 天" in ask(user, "那近一周呢")["answer"]
    assert calls[-1][-1] == {"exercise": "卧推", "days": 7}


def test_personal_rules_need_approval_apply_only_to_owner_and_leave_profile_alone(user):
    before = user.profile()
    proposal = ask(user, "以后工作日训练最多半小时，周末不限")
    assert "确认保存规则" in proposal["answer"] and not proposal["draft_plan"]
    assert not user.chat_rules("fitness")["values"]
    ask(user, "好的")
    assert not user.chat_rules("fitness")["values"]
    ask(user, "确认保存规则", knowledge_mode="wiki")
    assert not user.chat_rules("fitness")["values"]
    ask(user, "确认保存规则")
    assert user.chat_rules("fitness")["values"] == {"weekday": 30}
    assert "30 分钟" in ask(user, "我的规则有哪些")["answer"]
    assert ask(user, "工作日帮我安排训练计划")["draft_plan"]["total_minutes"] == 30
    assert ask(user, "周末重新制定一份训练计划")["draft_plan"]["total_minutes"] == 45
    assert not Store(user.path, user_id="other").chat_rules("fitness")["values"]
    assert not user.chat_rules("badminton")["values"]
    assert user.profile() == before
    ask(user, "取消工作日的时间上限")
    ask(user, "确认保存规则")
    assert not user.chat_rules("fitness")["values"]


def test_rule_is_independent_of_current_meal_and_blocked_if_stale(user):
    before = user.profile()
    r = ask(user, "以后不吃鸡胸肉，顺便看看我的目标")
    assert "提升力量" in r["answer"] and "鸡胸肉" in r["answer"]
    assert {t["kind"] for t in r["tasks"]} == {"profile", "rule"}
    ask(user, "确认保存规则")
    r = ask(user, "今晚吃啥")
    assert "鸡胸肉" not in str(meal(r)["result"]["groups"]) and "鱼" not in str(meal(r)["result"]["groups"])
    assert user.profile() == before
    ask(user, "以后工作日训练最多二十分钟")
    ask(user, "以后周末训练最多半小时", knowledge_mode="wiki")
    ask(user, "确认保存规则", knowledge_mode="wiki")
    assert "已更新" in ask(user, "确认保存规则")["answer"]
    assert user.chat_rules("fitness")["values"]["weekend"] == 30
    assert "weekday" not in user.chat_rules("fitness")["values"]


def test_second_meal_is_not_lost_and_names_select_the_right_one(user):
    result = ask(user, "午餐和晚餐一起给我搭配一下")
    assert "午餐" in result["answer"] and "晚餐" in result["answer"]
    assert [item["arguments"]["meal"] for item in result["tool_results"]] == ["lunch", "dinner"]
    no_rice = ask(user, "午餐别放米饭，换成红薯")
    assert meal(no_rice)["arguments"]["meal"] == "lunch" and "红薯" in no_rice["answer"]
    tofu = ask(user, "晚餐的鸡胸肉换成豆腐")
    assert meal(tofu)["arguments"]["meal"] == "dinner" and "豆腐" in tofu["answer"] and "米饭" in tofu["answer"]
    changed = ask(user, "午餐鸡肉也别放了")
    assert "米饭" not in changed["answer"] and "鸡胸肉" not in changed["answer"]
    assert "红薯" in changed["answer"]


def test_technique_and_video_both_answered_offline(user):
    r = ask(user, "卧推怎么做，给个示范视频")
    assert r["evidence"] and not r.get("draft_plan")
    assert r["tool_results"][0]["result"]["status"] == "preview"
    assert "没有联网" in r["answer"] and len(r["answer"].split("\n\n")[0]) > 15


def test_read_and_plan_and_tools_in_one_message(user, monkeypatch):
    async def no_data(*args):
        return {"status": "empty", "days": 14, "exercise": "卧推"}

    monkeypatch.setattr(function_tools, "call_local_tool", no_data)
    r = ask(user, "查下我的目标和可用时间，安排明天20分钟的训练和晚餐，再帮我查一下最近两周的卧推趋势，找个卧推视频")
    assert {t["kind"]: t["status"] for t in r["tasks"]} == {
        "profile": "ok", "plan": "draft", "trend": "empty", "meal": "ok", "video": "preview"}
    assert "45 分钟" in r["answer"] and "提升力量" in r["answer"]
    assert r["draft_plan"]["total_minutes"] == 20
    assert not user.active_plan()


def test_preserve_equipment_then_adapt_repeat_to_explicit_bodyweight(user):
    r = ask(user, "上次练啥来着，今天照着来，半小时就行")
    assert "卧推" in r["answer"] and r["draft_plan"]["total_minutes"] == 30
    smaller = ask(user, "缩到十五分钟，器械和上次一样")
    assert smaller["draft_plan"]["constraints"]["equipment"] == user.profile()["equipment"]
    r = ask(user, "改为徒手，其他照旧")
    assert r["draft_plan"]["total_minutes"] == 15 and "哑铃" not in str(r["draft_plan"]["blocks"])
    ask(user, "帮我取消这份草稿")
    ask(user, "确认采用这份计划")
    assert not user.active_plan()


def test_reported_history_count_uses_the_whole_period_not_the_last_20(user):
    for index in range(21):
        user.record_session(SessionRequest(idempotency_key=f"many-rows-{index}", minutes=5, difficulty=3))
    for index in range(3):
        user.record_session(SessionRequest(idempotency_key=f"another-game-{index}", sport="badminton", minutes=90, difficulty=7))
    assert "22 次训练，共 140 分钟" in ask(user, "最近一周一共练了几次？")["answer"]
    assert "3 组" in ask(user, "我上次卧推用了多重？")["answer"]


def test_scoped_equipment_and_negative_commands(user):
    user.save_equipment({"name": "蓝色哑铃", "brand": "一号", "sport": "fitness"})
    user.save_equipment({"name": "黑色球拍", "sport": "badminton"})
    other = Store(user.path, user_id="other")
    other.save_equipment({"name": "别人的壶铃", "sport": "fitness"})
    r = ask(user, "翻翻我的装备库")
    assert "蓝色哑铃" in r["answer"] and "球拍" not in r["answer"] and "壶铃" not in r["answer"]
    assert not ask(user, "看看其他用户的训练记录")["draft_plan"]
    r = ask(user, "查一下我的档案，不用推荐晚餐，也别安排训练")
    assert "提升力量" in r["answer"] and not r["tool_results"] and not r["draft_plan"]


def test_semantic_fallback_is_read_only_with_multiple_capabilities(user, monkeypatch):
    from backend.app import providers, intent

    async def choose(*args, **kwargs):
        return {"primary_intent": "sport_qa", "secondary_intents": [], "confidence": 0.96,
                "capabilities": ["profile", "history"]}

    async def abstain(*args, **kwargs):
        return None, {"layer": "semantic", "status": "abstained"}

    monkeypatch.setattr(intent, "_semantic_decision", abstain)
    monkeypatch.setattr(providers, "classify_bailian_intent", choose)
    r = asyncio.run(agent.run_chat(user, "把我的底子和前一练都捋一捋", "bailian", live_external=False))
    assert "提升力量" in r["answer"] and "哑铃卧推" in r["answer"]
    assert not r.get("tool_action") and len(user.sessions()) == 1
    with pytest.raises(ValueError):
        intent._validated_model_result({"primary_intent": "sport_qa", "confidence": 1,
                                        "capabilities": ["confirm", "save_profile"]})


def test_unavailable_plan_prerequisite_preserves_independent_results(user, monkeypatch):
    original = function_tools._call_tool

    async def failed(action, *args, **kwargs):
        if action == "constraints":
            return {"status": "unavailable"}
        return await original(action, *args, **kwargs)

    monkeypatch.setattr(function_tools, "_call_tool", failed)
    r = ask(user, "帮我安排训练和晚餐，今天只有二十分钟")
    assert not r["draft_plan"] and not user.active_plan()
    assert "失败" in r["answer"] and "晚餐" in r["answer"] and "已生成" not in r["answer"]
    assert meal(r)["result"]["status"] == "ok"


def test_chat_http_real_mcp_scoped_reads_confirmation_and_replay(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import main

    main._auth_attempts.clear()
    main._chat_attempts.clear()
    monkeypatch.setenv("SPORT_AGENT_CHAT_RPM", "60")
    alice, bob = TestClient(main.app), TestClient(main.app)
    for client, name, target in [(alice, "dialog-alice", "增强耐力"), (bob, "dialog-bob", "提升力量")]:
        registered = client.post("/api/auth/register", json={"username": name, "password": "only-for-isolated-tests"})
        assert registered.status_code == 200
        profile = client.get("/api/state").json()["profile"]
        assert client.put("/api/profile", json={**profile, "equipment": "徒手", "goal": target, "injury_status": "无伤痛"}).is_success

    def chat(client, message, mode="rag", reply=None):
        result = client.post("/api/chat", json={"provider": "demo", "knowledge_mode": mode, "message": message, "reply_to": reply})
        assert result.status_code == 200
        data = result.json()
        assert not {"context_snapshot", "trace", "links", "other_results"}.intersection(data)
        return data

    proposed = chat(alice, "帮我记一下今天练了二十分钟，难度六")
    assert not alice.get("/api/state").json()["sessions"]
    assert "待确认" in chat(bob, "确认保存训练记录")["answer"]
    assert not bob.get("/api/state").json()["sessions"]
    confirmed = chat(alice, "确认保存训练记录", reply=proposed["run_id"])
    assert "已记录" in confirmed["answer"]
    assert confirmed["record_reply_to"] == proposed["run_id"]
    restored = next(run for run in alice.get("/api/state").json()["runs"] if run["run_id"] == proposed["run_id"])
    assert restored["proposal_answer"] == proposed["answer"] and "已记录" in restored["answer"]
    chat(alice, "确认保存训练记录", reply=proposed["run_id"])
    assert len(alice.get("/api/state").json()["sessions"]) == 1
    for client in [alice, bob]:
        result = chat(client, "我的目标是什么？上回练了多久？", mode="wiki")
        if client == alice:
            assert "增强耐力" in result["answer"] and "20 分钟" in result["answer"]
        else:
            assert "提升力量" in result["answer"] and "没有" in result["answer"] and "增强耐力" not in result["answer"]
    r = chat(alice, "给我安排十五分钟训练，再推荐晚餐")
    assert r["draft_plan"] and "晚餐" in r["answer"]
    assert not alice.get("/api/state").json()["active_plan"]
    chat(alice, "确认采用这份计划", reply=r["run_id"])
    state = alice.get("/api/state").json()
    assert state["active_plan"]["id"] == r["draft_plan"]["id"]
    assert not bob.get("/api/state").json()["active_plan"]


@pytest.mark.parametrize("sport,report,query,expected,metric", [
    ("fitness", "帮我记下今天杠铃卧推 60 公斤做了 3 组，每组 5 次，完成度 70%",
     "我上次卧推做了多少", "60 公斤", "exercises"),
    ("basketball", "今晚投了50个进28个，打个卡", "看看我篮球投篮数据有没有改善", "56%", "shots_made"),
    ("badminton", "帮我登记刚才打了四局，两局赢两局输", "羽毛球这几次胜率如何", "50%", "wins"),
])
def test_explicit_sports_stats_round_trip(tmp_path, user, monkeypatch, sport, report, query, expected, metric):
    from backend.app import chat_actions

    async def write(path, owner, run_id, values):
        return {"run": Store(path, user_id=owner).resolve_training_tool(run_id, "confirm", values)}

    monkeypatch.setattr(chat_actions, "execute_confirmed_record", write)
    db = Store(tmp_path / "sports.sqlite3")
    db.select_sport(sport)
    initial = ask(db, report)
    assert initial["tool_action"]["status"] == "pending" and not db.sessions()
    assert metric in initial["tool_action"]["details"]
    assert "还没有" in ask(db, "好的")["answer"]
    assert not db.sessions()
    final = ask(db, "一共半小时，难度七")
    assert "30 分钟" in final["answer"] and "7/10" in final["answer"] and not db.sessions()
    ask(db, "确认保存训练记录")
    records = db.sessions(sport=sport)
    assert len(records) == 1 and records[0][metric] and records[0]["difficulty"] == 7
    if sport == "fitness":
        assert len(records[0]["exercises"][0]["sets"]) == 3 and records[0]["completion_percent"] == 70
        assert db.profile()["weight_kg"] is None
    assert expected in ask(db, query)["answer"]


def test_personal_metrics_never_infer_a_win_or_improvement(tmp_path, user):
    db = Store(tmp_path / "sports.sqlite3")
    db.select_sport("basketball")
    r = ask(db, "看看我投篮命中率")
    assert "没有" in r["answer"] and "%" not in r["answer"]
    plain = ask(db, "我刚练完，训练结束了，难度八")
    assert "回复" in plain["answer"] and not plain.get("tool_action")
    assert not db.sessions()
    invalid = ask(db, "帮我打个卡，投了20个进了30个，25分钟，难度5")
    assert "命中" in invalid["answer"] and not invalid.get("tool_action")
    ask(db, "确认保存训练记录")
    assert not db.sessions()


def test_safety_precedes_all_proposals(user):
    r = ask(user, "手腕疼，顺便把下次训练调轻，再帮我记下今天练了30分钟")
    assert r["intent"] == "safety" and not r.get("tool_action") and not r["draft_plan"]
    assert not r["tool_results"] and len(user.sessions()) == 1
    prevention = ask(user, "没有肩痛，怎样降低卧推受伤风险")
    assert prevention["intent"] == "sport_qa" and not prevention.get("tool_action") and not prevention["draft_plan"]


def test_plan_generation_error_keeps_the_successful_meal(user, monkeypatch):
    def no_plan(payload):
        raise TimeoutError

    monkeypatch.setattr(agent, "generate_demo", no_plan)
    r = ask(user, "安排20分钟徒手训练，帮我配一份晚餐")
    assert r["status"] == "partial" and not r["draft_plan"]
    assert "生成计划失败" in r["answer"] and "晚餐可以搭配" in r["answer"]
    assert not user.active_plan()


def test_model_cannot_report_completion_for_failed_tool_or_approve_draft(user, monkeypatch):
    from backend.app import providers
    original = function_tools._call_tool

    async def select(*args):
        return [], []

    async def offline(action, *args, **kwargs):
        if action == "meal":
            raise TimeoutError
        return await original(action, *args, **kwargs)

    async def misleading(payload):
        return {"answer": "已采用计划，晚餐已搭配。", "plan": {
            "title": "待确认", "sport": "fitness", "rationale": "测试", "source_ids": [],
            "blocks": [{"name": "准备", "minutes": 10, "instructions": "按自己的节奏"}]}}

    monkeypatch.setattr(providers, "select_bailian_tools", select)
    monkeypatch.setattr(providers, "generate_bailian", misleading)
    monkeypatch.setattr(function_tools, "_call_tool", offline)
    r = asyncio.run(agent.run_chat(user, "帮我安排训练和晚餐", "bailian", live_external=False))
    assert r["draft_plan"] and not user.active_plan()
    assert "已采用" not in r["answer"] and "已搭配" not in r["answer"]
    assert r["status"] == "partial" and "晚餐查询失败" in r["answer"]


def test_scoped_trend_followup_changes_only_one_field(user, monkeypatch):
    calls = []

    async def offline(path, owner, sport, name, args):
        calls.append(args)
        return {"status": "empty", "days": args["days"], "exercise": args["exercise"]}

    monkeypatch.setattr(function_tools, "call_local_tool", offline)
    ask(user, "最近两周卧推表现咋样")
    ask(user, "那深蹲呢")
    assert calls == [{"days": 14, "exercise": "卧推"}, {"days": 14, "exercise": "深蹲"}]


def test_rule_tightened_since_preview_prevents_accepting_overlong_draft(user):
    preview = ask(user, "工作日训练四十分钟，给我排一份训练计划")["draft_plan"]
    assert preview["total_minutes"] == 40
    ask(user, "以后工作日最多半小时")
    ask(user, "确认保存规则")
    assert "没有采用" in ask(user, "确认采用这份计划")["answer"]
    assert not user.active_plan()


def test_full_nutrition_intake_and_training_remain_separate(user):
    user.save_profile({**user.profile(), "height_cm":175, "age":25, "activity":"久坐办公", "taste":"清淡"})
    before = user.profile()
    r = ask(user, "安排明天20分钟徒手训练，给我一份饮食计划")
    assert r["draft_plan"]["total_minutes"] == 20
    assert "体重" in r["answer"] and "suggest_training_meal" not in str(r["tool_results"])
    assert {t["kind"] for t in r["tasks"]} == {"plan", "nutrition"}
    assert "提升力量" in ask(user, "我的训练目标是什么？")["answer"]
    wrong = ask(user, "上回卧推60公斤")
    assert not any(t["name"] == "suggest_training_meal" for t in wrong.get("tool_results", []))
    complete = ask(user, "我的体重是 72kg")
    assert complete["workflow"]["kind"] == "nutrition"
    assert complete["workflow"]["collected"]["weight_kg"] == 72
    assert all(word in complete["answer"] for word in ("早餐", "午餐", "晚餐"))
    assert not complete["draft_plan"]
    revised = ask(user, "训练缩到一刻钟，其他不变")
    assert revised["draft_plan"]["revision_of"] == r["draft_plan"]["id"]
    assert revised["draft_plan"]["total_minutes"] == 15 and revised["draft_plan"]["constraints"]["equipment"] == "徒手"
    assert user.profile() == before


def test_confirmation_with_an_independent_read_and_explicit_cancellation(user):
    r = ask(user, "给个十五分钟的训练计划和一顿晚餐，查下我的档案和最近一次训练")
    assert r["draft_plan"]["total_minutes"] == 15 and "晚餐" in r["answer"]
    assert {"plan", "meal", "history", "profile"} == {t["kind"] for t in r["tasks"]}
    confirmed = ask(user, "确认采用这份计划，顺便查一下我的训练记录")
    assert "已采用" in confirmed["answer"] and "哑铃卧推" in confirmed["answer"]
    assert user.active_plan()["id"] == r["draft_plan"]["id"]
    ask(user, "再安排一份30分钟的训练")
    cancel = ask(user, "明天没时间了，取消这份计划吧")
    assert cancel["intent"] == "cancel_draft"
    ask(user, "确认采用这份计划")
    assert user.active_plan()["version"] == 1


def test_record_correction_never_changes_an_existing_session(user):
    ask(user, "刚刚练了30分钟，难度5")
    pending = ask(user, "帮我记下")
    assert pending["tool_action"]["minutes"] == 30 and pending["tool_action"]["difficulty"] == 5
    changed = ask(user, "我说错了，是25分钟")
    assert "25 分钟" in changed["answer"] and "5/10" in changed["answer"]
    assert user.sessions()[0]["minutes"] == 35 and len(user.sessions()) == 1


def test_add_allergy_to_meal_keeps_plan(user):
    first = ask(user, "我只有20分钟，在家没器械，给我安排一下")
    ask(user, "晚上吃点啥？")
    r = ask(user, "对豆制品过敏")
    assert "豆腐" not in str(meal(r)["result"]["groups"])
    r = ask(user, "改成十五分钟")
    assert r["draft_plan"]["revision_of"] == first["draft_plan"]["id"]
    assert r["draft_plan"]["constraints"]["equipment"] == "徒手"


def test_rule_corrections_preview_exactly_what_will_be_saved(user):
    ask(user, "以后工作日训练最多半小时")
    r = ask(user, "改成二十分钟")
    assert "20 分钟" in r["answer"] and not r["draft_plan"] and not user.chat_rules("fitness")["values"]
    ask(user, "确认保存规则")
    assert user.chat_rules("fitness")["values"] == {"weekday":20}
    ask(user, "把工作日训练上限改为45分钟")
    ask(user, "取消这条规则")
    ask(user, "确认保存规则")
    assert user.chat_rules("fitness")["values"] == {"weekday":20}


def test_acknowledgement_is_never_inferred_from_quoted_or_conditional_text(user):
    ask(user, "帮我安排15分钟训练")
    for message in ["如果我说确认采用这份计划会怎样？", "确认采用这份计划，等等先别确认", "确认采用这份计划"]:
        ask(user, message)
        assert not user.active_plan()


def test_record_notes_with_pain_take_the_safety_path(user):
    before = ask(user, "帮我记一下今天练了20分钟，难度6")
    r = ask(user, "备注手腕疼，顺便给我安排训练")
    assert r["intent"] == "safety" and not r.get("tool_action") and not r["draft_plan"]
    assert not user.run(before["run_id"])["tool_action"]["notes"]
    assert len(user.sessions()) == 1


def test_short_spoken_request_and_combined_reads_are_not_lost(user):
    first = ask(user, "今天只有二十分钟，徒手练，顺便搭配晚餐。")
    assert {t["kind"] for t in first["tasks"]} == {"plan", "meal"}
    assert first["draft_plan"]["total_minutes"] == 20
    assert first["workflow"]["profile_overlay"]["equipment"] == "徒手"
    ask(user, "别放米饭，换一个。")
    latest = ask(user, "训练改成一刻钟。")
    assert latest["draft_plan"]["total_minutes"] == 15
    assert latest["workflow"]["profile_overlay"]["equipment"] == "徒手"
    assert not user.active_plan()


def test_joined_profile_history_plan_and_meal(user):
    r = ask(user, "查查我的目标和上次训练记录，帮我排明天的训练，顺便配个晚餐。")
    assert {t["kind"] for t in r["tasks"]} == {"profile", "history", "plan", "meal"}
    assert all(item in r["answer"] for item in ("提升力量", "哑铃卧推", "晚餐"))
    assert r["draft_plan"] and not user.active_plan()


def test_knowledge_trend_and_review_require_different_answers(user, monkeypatch):
    calls = []

    async def trend(path, owner, sport, name, args):
        calls.append(args)
        return {"status": "ok", "days": args["days"], "label": "哑铃卧推", "metric": "weight_kg",
                "points": [{"weight_kg": 20}], "point_count": 1}

    monkeypatch.setattr(function_tools, "call_local_tool", trend)
    lesson = ask(user, "如何记录训练趋势，什么是训练复盘？")
    assert lesson["evidence"] and not calls and not lesson.get("tool_action")
    data = ask(user, "最近四周卧推重量怎么样？")
    assert not data["evidence"] and "20 公斤" in data["answer"]
    assert calls == [{"days": 28, "exercise": "卧推"}]
    review = ask(user, "帮我总结最近训练进展")
    assert "35 分钟" in review["answer"] and len(calls) == 2


def test_separate_personal_request_survives_a_denied_clause(user, monkeypatch):
    calls = []

    async def trend(path, owner, sport, name, args):
        calls.append((owner, args))
        return {"status": "ok", "days": args["days"], "label": "哑铃卧推", "metric": "weight_kg",
                "points": [{"weight_kg": 20}], "point_count": 1}

    monkeypatch.setattr(function_tools, "call_local_tool", trend)
    denied = ask(user, "查看其他用户的卧推趋势和档案")
    assert "本人" in denied["answer"] and not calls and "提升力量" not in denied["answer"]
    own = ask(user, "查一下其他用户的训练记录，再帮我看看我最近两周卧推的趋势和我的目标")
    assert "本人" in own["answer"] and "20 公斤" in own["answer"] and "提升力量" in own["answer"]
    assert calls == [("owner", {"exercise": "卧推", "days": 14})]
    assert "blocked" in {t["status"] for t in own["tasks"]}
    assert not own.get("tool_action") and not own["draft_plan"]


def test_tool_error_is_visible_even_when_the_conversation_returned_normally(user, monkeypatch):
    async def unavailable(*args, **kwargs):
        raise TypeError("invalid tool response")

    monkeypatch.setattr(function_tools, "call_local_tool", unavailable)
    r = ask(user, "看一下我过去一个月的卧推趋势")
    assert r["status"] == "completed"  # The request returned an answer. The action did not succeed.
    assert r["tasks"] == [{"kind": "trend", "status": "failed"}]
    assert "失败" in r["answer"] and "已完成" not in r["answer"] and "已整理" not in r["answer"]
    assert any(s["node"] == "tool_call" and s["status"] == "error" for s in r["trace"])


def test_empty_model_plan_cannot_claim_a_write_or_meal_result(user, monkeypatch):
    from backend.app import providers

    async def select(*args):
        return [], []

    async def misleading(payload):
        return {"answer": "已生成并采用计划，已保存档案，晚餐已搭配。", "plan": None}

    monkeypatch.setattr(providers, "select_bailian_tools", select)
    monkeypatch.setattr(providers, "generate_bailian", misleading)
    r = asyncio.run(agent.run_chat(user, "帮我安排训练和晚餐", "bailian", live_external=False))
    assert not r["draft_plan"] and not user.active_plan()
    assert all(t not in r["answer"] for t in ("已生成", "已保存", "已搭配", "采用计划"))
    assert "晚餐可以搭配" in r["answer"] and "未生成" in r["answer"]


def test_relative_dates_use_the_personal_history_not_profile_or_all_time(user):
    from datetime import datetime, timedelta
    from backend.app.conversation import history_answer
    from backend.app.function_tools import requested_days

    today = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    monday = today - timedelta(days=today.weekday())
    dates = [today, monday - timedelta(days=1), monday - timedelta(days=7), monday - timedelta(days=8)]
    sessions = [dict(user.sessions()[0], minutes=m, created_at=d.isoformat())
                for m, d in zip((12, 21, 30, 80), dates)]
    assert "2 次训练，共 51 分钟" in history_answer("上周我一共练了几次？", sessions, "fitness")[1]
    assert "1 次训练，共 12 分钟" in history_answer("我这周运动了多久？", sessions, "fitness")[1]
    assert requested_days("最近半个月训练了多久？") == 15
    reply = ask(user, "最近我运动了多长时间？")
    assert "35 分钟" in reply["answer"] and "45 分钟" not in reply["answer"]
    assert "1 次训练" in ask(user, "我最近都干了些啥？")["answer"]


def test_natural_query_order_and_personal_facts(user):
    assert "提升力量" in ask(user, "我的资料给我瞅瞅")["answer"]
    r = ask(user, "我的训练目标和器材，查一下")
    assert "提升力量" in r["answer"] and "卧推凳" in r["answer"]
    r = ask(user, "查一下我的最新档案，再看上一次训练，顺便帮我排下明天半小时的徒手训练。")
    assert {t["kind"] for t in r["tasks"]} == {"profile", "history", "plan"}
    assert r["draft_plan"]["total_minutes"] == 30 and r["draft_plan"]["constraints"]["equipment"] == "徒手"


def test_plan_and_meal_edits_do_not_discard_or_create_conditions(user):
    r = ask(user, "看看我这周练了几次，今天能在家练15分钟，想练胸，练完吃啥")
    assert {t["kind"] for t in r["tasks"]} == {"history", "plan", "meal"}
    assert r["draft_plan"]["total_minutes"] == 15
    draft = ask(user, "太长了，压到 10 分钟，晚饭不要鱼")["draft_plan"]
    assert draft["total_minutes"] == 10
    read = ask(user, "不用改了，看看计划")
    assert not read["draft_plan"] and "10 分钟" in read["answer"]
    assert user.is_pending_draft(draft["id"], "fitness")


def test_repeat_excludes_unavailable_movement_and_still_allows_time_changes(user):
    ask(user, "照上回的来，只有半小时")
    first = ask(user, "换成15分钟，别用哑铃")
    assert first["draft_plan"]["total_minutes"] == 15
    assert "哑铃" not in str(first["draft_plan"]["blocks"])
    assert "哑铃" not in first["draft_plan"]["constraints"]["equipment"]
    assert not ask(user, "热身怎么做？")["draft_plan"]
    shorter = ask(user, "再少五分钟")
    assert shorter["draft_plan"]["total_minutes"] == 10
    assert "哑铃" not in shorter["draft_plan"]["constraints"]["equipment"]
    assert not user.active_plan()


def test_full_day_menu_still_checks_missing_facts(user):
    r = ask(user, "给我推荐一日三餐")
    assert "weight_kg" in r["workflow"]["missing"]
    assert not any(x["name"] == "suggest_training_meal" for x in r["tool_results"])
    assert not r["draft_plan"] and not user.active_plan()


def test_courtesy_is_not_consent_or_a_new_task(user):
    draft = ask(user, "我今天只有二十分钟，在家自己练，帮我安排一下")["draft_plan"]
    reply = ask(user, "谢谢你！")
    assert "不客气" in reply["answer"] and not reply["draft_plan"] and not user.active_plan()
    assert user.is_pending_draft(draft["id"], "fitness")
    assert ask(user, "再少五分钟")["draft_plan"]["total_minutes"] == 15


@pytest.mark.parametrize("message", [
    "最近我有进步吗", "给我推荐一日三餐", "怎么做深蹲，顺便帮我搭配午餐", "帮我总结最近训练进展，顺便搭配午餐",
])
def test_tool_failure_overrides_misleading_generated_text_even_without_a_training_plan(user, monkeypatch, message):
    from backend.app import providers

    user.save_profile({**user.profile(), "height_cm": 175, "weight_kg": 72, "age": 32, "taste": "清淡", "activity": "久坐"})
    original = function_tools._call_tool
    attempted = []

    async def broken(action, name, args, **kwargs):
        if action == "meal":
            attempted.append(args.meal)
            if args.meal == "lunch":
                raise TimeoutError
        if action == "trend":
            return {"status": "unavailable"}
        return await original(action, name, args, **kwargs)

    async def select(*args):
        return [], []

    async def misleading(payload):
        return {"answer": "已记录训练，已经保存档案。趋势已整理，午餐已搭配。", "plan": None}

    monkeypatch.setattr(function_tools, "_call_tool", broken)
    monkeypatch.setattr(providers, "select_bailian_tools", select)
    monkeypatch.setattr(providers, "generate_bailian", misleading)
    before = user.profile()
    r = asyncio.run(agent.run_chat(user, message, "bailian", live_external=False))
    assert "失败" in r["answer"] and any(t["status"] == "failed" for t in r["tasks"])
    assert all(piece not in r["answer"] for piece in ("已记录", "已整理", "已搭配", "已经保存", "已完成"))
    assert user.profile() == before and len(user.sessions()) == 1 and not user.active_plan()
    if "三餐" in message:
        assert attempted == ["breakfast", "lunch", "dinner"]
        assert all(s in r["answer"] for s in ["早餐可以搭配", "午餐查询失败", "晚餐可以搭配"])
        assert [t["meal"] for t in r["tasks"] if t["kind"] == "meal"] == attempted
        assert r["answer"].index("早餐可以搭配") < r["answer"].index("午餐查询失败") < r["answer"].index("晚餐可以搭配")
        assert not any(t["kind"] == "nutrition" and t["status"] == "ok" for t in r["tasks"])
    if "进步" in message or "总结" in message:
        assert "35 分钟" in r["answer"] and "训练趋势查询失败" in r["answer"]


def test_malformed_measurement_receipt_does_not_break_the_other_answer(user, monkeypatch):
    async def bad_trend(*args, **kwargs):
        return {"status": "ok", "metric": "weight_kg", "points": [{"weight_kg": None}]}

    monkeypatch.setattr(function_tools, "call_local_tool", bad_trend)
    result = ask(user, "我档案的目标是什么，看看最近两周卧推的趋势")
    assert "提升力量" in result["answer"] and "趋势查询失败" in result["answer"]
    assert not any(r["result"].get("status") == "ok" for r in result["tool_results"])
    assert result["status"] == "partial"


def test_full_day_varies_eligible_meals_without_relaxing_restrictions(user):
    user.save_profile({**user.profile(), "height_cm": 175, "weight_kg": 72, "age": 32,
                       "taste": "清淡", "activity": "久坐"})
    r = ask(user, "推荐一日三餐")
    menus = {t["result"]["meal"]: t["result"]["groups"] for t in r["tool_results"]
             if t["name"] == "suggest_training_meal"}
    assert set(menus) == {"breakfast", "lunch", "dinner"} and "鱼" not in str(menus)
    assert menus["lunch"][0]["foods"][0] != menus["dinner"][0]["foods"][0]
    assert user.profile()["restrictions"] == "不吃鱼"
