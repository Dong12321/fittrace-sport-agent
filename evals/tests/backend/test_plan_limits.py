"""Contrast pairs from 009. Tests here run without models or external services."""
from uuid import uuid4

import pytest

from backend.app.agent import validate_plan
from backend.app.coaching_workflow import prepare_workflow
from backend.app.intent import classify_by_rules
from backend.app.models import GeneratedPlan, Profile
from backend.app.store import Store, Conflict


def profile(**values):
    return Profile(**{"equipment": "杠铃、卧推凳和哑铃", "goal": "提升力量", "injury_status": "无伤痛",
                      "available_minutes": 30, **values}).model_dump()


class Empty:
    def runs(self):
        return []


@pytest.mark.parametrize("text", [
    "今天没有哑铃", "手边没带哑铃", "我不想用哑铃", "今天不用哑铃", "哑铃坏了",
    "请制定不需要哑铃的计划", "没有哑铃，杠铃还有",
])
def test_partial_exclusions_preserve_other_equipment(text):
    result = prepare_workflow(Empty(), text, "plan_create", None, profile())
    gear = result["collected"]["equipment"]
    assert "哑铃" not in gear and "杠铃" in gear


@pytest.mark.parametrize("text", ["无器材", "只能自重训练", "器械都没有", "徒手", "今天只能徒手", "家里没器材"])
def test_no_gear_replaces_profile(text):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile())
    assert "徒手" in w["collected"]["equipment"] and "杠铃" not in w["collected"]["equipment"]


@pytest.mark.parametrize("text", ["没有哑铃", "还不确定有没有哑铃", "可能能借到杠铃", "没说过有器材"])
def test_partial_negation_or_uncertainty_is_not_a_positive_inventory(text):
    wf = prepare_workflow(Empty(), text, "plan_create", None, profile(equipment=""))
    assert wf["status"] == "waiting_information" and wf["missing"] == ["equipment"]


@pytest.mark.parametrize("text,field", [("不确定有没有搭档", "has_partner"),
    ("球场还不确定", "has_court"), ("可能15分钟也可能30分钟", "available_minutes"),
    ("这次只有哑铃，又说没有哑铃", "equipment")])
def test_ambiguous_constraints_are_not_inferred_from_defaults(text, field):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile(has_court=True, has_partner=True))
    assert w["status"] == "waiting_information" and w["missing"] == [field]
    assert w["questions"] and field not in w["collected"]


def test_multiple_corrections_during_a_single_intake(tmp_path):
    db = Store(tmp_path / "user.sqlite3")
    original = db.save_profile(profile(injury_status=""))
    def turn(msg, intent="sport_qa"):
        w = prepare_workflow(db, msg, intent, None, original)
        assert w
        db.save_run({"run_id": uuid4().hex, "sport": "fitness", "workflow": w})
        return w
    turn("请安排训练，只有15分钟，没有场地，一个人，器材只有哑铃", "plan_create")
    two = turn("哑铃坏了，现在只有弹力带")
    assert two["missing"] == ["injury_status"]
    three = turn("时间改成二十分钟，球场刚订好了")
    assert three["collected"]["has_court"] is True
    last = turn("无伤痛")
    assert last["status"] == "ready"
    facts = last["collected"]
    assert facts["available_minutes"] == 20 and not facts["has_partner"] and facts["has_court"]
    assert "弹力带" in facts["equipment"] and "哑铃" not in facts["equipment"]
    assert db.profile() == original


@pytest.mark.parametrize("text,minutes", [
    ("今天只练一刻钟", 15), ("只有半个小时", 30), ("今天只有一小时", 60),
    ("今天只剩二十五分钟", 25), ("练了30分钟，下一次改为一刻钟", 15),
    ("只有 20 分钟，后面改成 10 分钟", 10),
])
def test_duration_wording(text, minutes):
    state = prepare_workflow(Empty(), text, "plan_create", None, profile(available_minutes=45))
    assert state["collected"]["available_minutes"] == minutes


@pytest.mark.parametrize("text,expected", [
    ("讲解热身，不要给我安排训练计划", "sport_qa"),
    ("今天不需要你帮我出计划，只讲动作", "sport_qa"),
    ("别给我排课，解释热身", "sport_qa"),
    ("如何给自己制定训练计划", "sport_qa"),
    ("我只想了解如何热身，今天没场地", "sport_qa"),
    ("给我安排一份不用哑铃的训练计划", "plan_create"),
    ("请帮我出一份徒手训练计划", "plan_create"),
    ("给我排个训练计划", "plan_create"),
    ("我没有场地，帮我调整之前的训练", "plan_adjust"),
    ("今天训练了30分钟，下一次帮我改成20分钟", "plan_adjust"),
    ("今天膝盖疼，不要给我安排计划", "safety"),
])
def test_affirmative_and_negative_plan_requests(text, expected):
    result = classify_by_rules(text)
    assert result and result.primary_intent == expected


def workout(name, instructions, **kwargs):
    return GeneratedPlan.model_validate({"title": "本次训练", "sport": "fitness", "rationale": "示例",
        "blocks": [dict(name=name, instructions=instructions, minutes=10, **kwargs)]})


@pytest.mark.parametrize("name,instructions", [
    ("杠铃卧推", "控制动作"), ("力量训练", "拿起一对哑铃完成"), ("使用弹力带", "重复"),
    ("壶铃动作", "控制动作"), ("双人对练", "相互配合"), ("场上练习", "到球场完成训练"),
])
def test_missing_flags_do_not_exempt_implied_dependencies(name, instructions):
    with pytest.raises(ValueError):
        validate_plan(workout(name, instructions), profile(equipment="徒手"), [])


def test_declared_dependencies_and_negative_references():
    item = workout("基础动作", "控制动作", required_equipment=["弹力带"])
    assert validate_plan(item, profile(equipment="瑜伽垫和弹力带"), []) == 10
    with pytest.raises(ValueError):
        validate_plan(item, profile(equipment="徒手"), [])
    assert validate_plan(workout("徒手训练", "无需杠铃和哑铃，按熟悉的动作练习"), profile(equipment="徒手"), []) == 10


def test_cannot_bypass_draft_guard_or_later_profile_check(tmp_path):
    db = Store(tmp_path / "plan.sqlite3")
    body = profile(equipment="徒手")
    db.save_profile(body)
    proposal = workout("杠铃卧推", "使用杠铃和卧推凳").model_dump()
    with pytest.raises(ValueError):
        db.save_draft({**proposal, "temporary_equipment": ["杠铃", "卧推凳"]}, 0, body)
    available = db.save_profile(profile())
    stored = db.save_draft(proposal, 0, available)
    db.save_profile(body)
    with pytest.raises(Conflict):
        db.confirm(stored["id"], 0)
    assert not db.active_plan()


def test_solo_preference_is_not_a_statement_about_the_saved_partner():
    current = profile(has_partner=True)
    w = prepare_workflow(Empty(), "没订到球场，还是自己练", "plan_create", None, current)
    assert w["collected"]["has_partner"] is False
    assert current["has_partner"] is True


@pytest.mark.parametrize("text", ["没场地，帮我把场上动作换掉", "今天没有哑铃，把相关动作都替换掉",
                                  "球馆订不到了，改成不依赖场地的内容", "没有球友，双人练习全换掉"])
def test_change_a_requirement_is_an_adjustment(text):
    assert classify_by_rules(text).primary_intent == "plan_adjust"


@pytest.mark.parametrize("text,expected", [
    ("一个小时二十分钟", 80), ("今天只有1小时20分钟", 80), ("我有2个半小时", 150),
    ("今天只有1.5小时", 90), ("今天有0.5小时", 30), ("一百二十分钟", 120),
    ("今天一共能练20分钟，其中热身5分钟", 20), ("只有20分钟，刚才已经练了40分钟", 20),
    ("这次可以用四十分钟", 40), ("今天只有15分", 15),
])
def test_compound_durations(text, expected):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile(available_minutes=45))
    assert w["collected"].get("available_minutes") == expected and w["status"] == "ready"


@pytest.mark.parametrize("text,field", [
    ("15分钟或30分钟", "available_minutes"), ("15到30分钟", "available_minutes"),
    ("约12.5分钟", "available_minutes"), ("没时间", "available_minutes"),
    ("今天有场地，没有场地", "has_court"), ("有搭档，又说没搭档", "has_partner"),
    ("可能用哑铃或弹力带", "equipment"),
])
def test_ask_instead_of_silently_taking_last_number_or_flag(text, field):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile())
    assert w["status"] == "waiting_information" and w["missing"] == [field]


@pytest.mark.parametrize("text,changes", [
    ("没订上场地，没人陪我", {"has_court": False, "has_partner": False}),
    ("场地有，搭档没有", {"has_court": True, "has_partner": False}),
    ("球场和搭档都没了", {"has_court": False, "has_partner": False}),
    ("有朋友陪练", {"has_partner": True}), ("这次不用搭档", {"has_partner": False}),
    ("场地不行", {"has_court": False}), ("球馆订不到，改成在家", {"has_court": False}),
])
def test_alternative_availability_wording(text, changes):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile())
    assert w["status"] == "ready"
    for key, expected in changes.items():
        assert w["collected"].get(key) is expected


@pytest.mark.parametrize("text,expected", [
    ("没带哑铃，只有篮球", "篮球"), ("哑铃和杠铃都没带", "篮球"),
    ("没有哑铃，只带了球拍", "球拍"), ("没带哑铃也没带杠铃", "篮球"),
    ("没有篮球，只有瑜伽垫", "瑜伽垫"), ("今天只有一对哑铃", "哑铃"),
])
def test_compound_inventory(text, expected):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile(equipment="哑铃、杠铃和篮球"))
    assert w["collected"].get("equipment") == expected


@pytest.mark.parametrize("text", [
    "不需要搭档但要在球场练习", "在场内进行双打", "与队友配合传球", "让球友喂球",
    "去球场完成折返跑", "拿着篮球做运球练习", "使用羽毛球拍和羽毛球", "通过拉力器练背",
])
def test_implied_requirements_in_instructions(text):
    with pytest.raises(ValueError):
        validate_plan(workout("动作练习", text), profile(equipment="徒手"), [])


@pytest.mark.parametrize("text,expected", [
    ("下次不练腿了，换上肢", "plan_adjust"), ("下次别练上肢，换下肢", "plan_adjust"),
    ("今晚一个人可以练什么篮球内容", "plan_create"), ("我独自能练什么", "plan_create"),
    ("为什么这次的计划要30分钟", "sport_qa"), ("解释一下计划里的器材有什么用", "sport_qa"),
])
def test_change_activity_and_plan_questions(text, expected):
    assert classify_by_rules(text).primary_intent == expected


@pytest.mark.parametrize("text", ["给我一份训练计划", "我要一个健身计划", "我想要一份训练计划",
                                    "来份训练方案", "给我一套羽毛球训练计划", "想要一张训练课表"])
def test_plain_request_without_the_word_arrange(text):
    result = classify_by_rules(text)
    assert result and result.primary_intent == "plan_create"


@pytest.mark.parametrize("text", [
    "不用安排计划，只想知道热身要多久", "训练计划通常包含什么", "训练计划里的30分钟是什么意思",
    "只解释训练方案，不要安排计划", "健身计划有什么用？",
])
def test_plan_as_topic_is_not_a_request_to_train(text):
    result = classify_by_rules(text)
    assert result and result.primary_intent == "sport_qa"


@pytest.mark.parametrize("text", ["器材换成弹力带", "今天只有弹力带", "只有一根弹力带，15分钟"])
def test_equipment_is_not_a_goal(text):
    w = prepare_workflow(Empty(), text, "plan_adjust", None, profile(goal="保持体能"))
    assert w["collected"]["goal"] == "保持体能"
    assert w["collected"]["equipment"] == "弹力带"
    missing = prepare_workflow(Empty(), text, "plan_create", None, profile(goal=""))
    assert "goal" in missing["missing"]


@pytest.mark.parametrize("text", ["今天只有半小时，想做五分钟热身", "我只有30分钟，留5分钟放松"])
def test_total_budget_not_replaced_by_component(text):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile(available_minutes=45))
    assert w["collected"]["available_minutes"] == 30


@pytest.mark.parametrize("text", ["今天不用器械", "器械暂时没有", "不想用器械", "我不需要任何器材"])
def test_equipment_free_variants(text):
    w = prepare_workflow(Empty(), text, "plan_create", None, profile())
    assert w["collected"]["equipment"] == "徒手"


@pytest.mark.parametrize("text,body", [
    ("今天练胸", "胸"), ("今晚练背", "背"), ("我明天练一下上肢", "上肢"),
    ("下次就练核心", "核心"), ("今天练腿，只有15分钟", "腿"),
])
def test_short_time_and_focus_are_a_request_for_a_draft(text, body):
    result = classify_by_rules(text)
    assert result and result.primary_intent == "plan_create"
    w = prepare_workflow(Empty(), text, "plan_create", None, profile(goal=""))
    assert w["status"] == "ready" and body in w["collected"]["goal"]


@pytest.mark.parametrize("text,expected", [
    ("今天练胸怎么练？", "sport_qa"), ("练胸有什么技巧", "sport_qa"),
    ("今天练完胸了", "training_record"), ("今天不练胸，别给我安排计划", "sport_qa"),
    ("今天胸口疼，能练胸吗？", "safety"), ("怎么办呀", "clarify"),
])
def test_questions_history_and_safety_do_not_create_body_part_plans(text, expected):
    result = classify_by_rules(text)
    assert result and result.primary_intent == expected


@pytest.fixture
def ready_draft():
    saved = profile(equipment="哑铃", has_partner=True, has_court=False)
    workflow = prepare_workflow(Empty(), "给我安排训练，只有20分钟，刚订到球场，只有弹力带",
                                "plan_create", None, saved)
    assert workflow["status"] == "ready"

    class Ready:
        def runs(self):
            return [{"sport": "fitness", "draft_plan": {"id": "draft1"}, "workflow": workflow}]

        def is_pending_draft(self, identifier, sport):
            return identifier == "draft1" and sport == "fitness"

    def intake(text):
        rule = classify_by_rules(text)
        return prepare_workflow(Ready(), text, rule.primary_intent if rule else "sport_qa", None, saved)
    return intake


@pytest.mark.parametrize("text,change", [
    ("只剩一刻钟", {"available_minutes": 15}), ("我一个人", {"has_partner": False}),
    ("这次我自己练", {"has_partner": False}), ("刚刚球馆取消了", {"has_court": False}),
    ("今天只有壶铃", {"equipment": "壶铃"}), ("改用瑜伽垫", {"equipment": "瑜伽垫"}),
    ("今天只能自重训练", {"equipment": "徒手"}),
])
def test_every_parsed_constraint_can_revise_a_draft(ready_draft, text, change):
    w = ready_draft(text)
    assert w and w.get("revision_of") == "draft1" and w["status"] == "ready"
    baseline = profile(equipment="弹力带", has_court=True, has_partner=True, available_minutes=20)
    assert {**baseline, **w["profile_overlay"]} == {**baseline, **change}
    assert w["collected"]["available_minutes"] == change.get("available_minutes", 20)
    assert w["collected"]["equipment"] == change.get("equipment", "弹力带")
    assert w["collected"]["has_court"] == change.get("has_court", True)


@pytest.mark.parametrize("text", [
    "有哑铃吗？", "没哑铃怎么办？", "如果只有10分钟怎么办？", "我可以练30分钟吗",
    "弹力带有什么用", "讲一下哑铃，只有15分钟", "有场地会有什么区别？", "讲讲弹力带的用法",
])
def test_questions_never_supersede_a_draft(ready_draft, text):
    assert ready_draft(text) is None
    assert classify_by_rules(text).primary_intent == "sport_qa"


@pytest.mark.parametrize("text", ["请再给我一份30分钟的训练计划", "重新来一份训练计划，30分钟",
                                   "给我一份新的30分钟训练计划"])
def test_new_requests_do_not_inherit_pending_conditions(ready_draft, text):
    w = ready_draft(text)
    assert w and not w.get("revision_of") and not w["resumed"]
    assert w["collected"]["available_minutes"] == 30 and w["collected"]["equipment"] == "哑铃"
    assert "has_court" not in w["collected"]


def test_conflicting_budget_and_request_require_clarification(ready_draft):
    w = ready_draft("我只有10分钟，安排20分钟训练")
    assert w["status"] == "waiting_information" and w["missing"] == ["available_minutes"]
    assert w["collected"]["equipment"] == "弹力带" and w["collected"]["has_court"]


@pytest.mark.parametrize("text", ["能不能给我一份训练计划？", "帮我安排今天的训练好吗？", "可以帮我把训练改成20分钟吗？"])
def test_polite_requests_can_still_plan(text):
    assert classify_by_rules(text).primary_intent in ("plan_adjust", "plan_create")


@pytest.mark.parametrize("text", ["我的体重是60公斤", "我对鸡蛋过敏", "我喜欢吃米饭", "这是刚才的安排吗？"])
def test_unrelated_messages_do_not_replace_training_draft(ready_draft, text):
    assert ready_draft(text) is None


def test_question_mark_alone_cannot_reverse_a_request(ready_draft):
    assert classify_by_rules("今天一个人能练什么羽毛球内容？").primary_intent == "plan_create"
    w = ready_draft("能否把时间缩短到15分钟？")
    assert w["revision_of"] == "draft1" and w["collected"]["available_minutes"] == 15


def test_failed_replacement_keeps_prior_row_and_a_confirm_race_wins(tmp_path):
    db = Store(tmp_path / "race.sqlite3")
    p = db.save_profile(profile(equipment="徒手"))
    proposal = workout("徒手动作", "熟悉动作").model_dump()
    first = db.save_draft(proposal, 0, p)
    with pytest.raises(ValueError):
        db.save_draft(workout("杠铃卧推", "使用杠铃").model_dump(), 0, p, revision_of=first["id"])
    assert db.is_pending_draft(first["id"], "fitness")
    activated = db.confirm(first["id"], 0)
    with pytest.raises(Conflict):
        db.save_draft(proposal, 0, p, revision_of=first["id"])
    assert db.active_plan() == activated and db.profile() == p
