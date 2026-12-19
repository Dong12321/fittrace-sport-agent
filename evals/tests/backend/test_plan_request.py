"""Issue 006. A request for a plan and a question about planning have different effects."""
import pytest

from backend.app.intent import classify_by_rules


@pytest.mark.parametrize(("message", "intent"), [
    ("我刚开始健身，想制定一个适合我的训练计划。", "plan_create"),
    ("请给我制定一个可以在家完成的训练计划。", "plan_create"),
    ("怎么制定训练计划？", "sport_qa"),
    ("如何制定一个适合我的训练计划？", "sport_qa"),
    ("我想知道怎样制定训练计划", "sport_qa"),
    ("不想制定训练计划，只想问动作", "sport_qa"),
    ("我不想制定一个适合我的训练计划。", "sport_qa"),
    ("我膝盖疼，想制定一个适合我的训练计划", "safety"),
])
def test_distinguishes_planning_from_learning(message, intent):
    result = classify_by_rules(message)
    assert result is not None and result.primary_intent == intent


@pytest.mark.parametrize(("message", "intent"), [
    ("别采用这份安排了", "cancel_draft"),
    ("请不要用刚刚的计划", "cancel_draft"),
    ("刚才那套课表我不要了", "cancel_draft"),
    ("请撤掉这份草稿", "cancel_draft"),
    ("刚才的安排就当我没说", "cancel_draft"),
    ("不用上次的调整了", "cancel_draft"),
    ("这一版先搁置，不要确认", "cancel_draft"),
    ("如何取消未确认的草稿？", "sport_qa"),
    ("我想知道怎样撤回刚才的计划", "sport_qa"),
    ("取消明天训练中的跑步部分", "plan_adjust"),
    ("不要取消草稿，帮我调整时长", "plan_adjust"),
    ("膝盖疼，别采用这份计划", "safety"),
    ("给我制定不用哑铃的训练计划", "plan_create"),
    ("讲讲训练后拉伸的基本原则，不用生成计划", "sport_qa"),
    ("我不想用器械，帮我制定训练计划", "plan_create"),
    ("不用制定训练计划，给我讲讲技巧", "sport_qa"),
    ("请帮我取消本次训练计划", "cancel_draft"),
    ("请取消训练计划中的热身部分", "plan_adjust"),
])
def test_rejecting_a_draft_is_distinct_from_editing_it(message, intent):
    result = classify_by_rules(message)
    assert result is not None and result.primary_intent == intent
