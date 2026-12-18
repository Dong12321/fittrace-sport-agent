import asyncio

import pytest

from backend.app import function_tools, providers
from backend.app.agent import run_chat, tool_answer
from backend.app.store import Store


def test_single_meal_merges_profile_workflow_message_and_model_exclusions(monkeypatch):
    async def select(message, sport, schemas, observations=None):
        calls = [] if observations else [
            {"name": "suggest_training_meal", "arguments": {"exclusions": ["鸡肉"], "vegetarian": False}},
        ]
        return calls, []

    monkeypatch.setattr(providers, "select_bailian_tools", select)
    results = asyncio.run(function_tools.execute_tools(
        ["meal"], message="推荐晚餐，不能吃鹰嘴豆", sport="fitness", profile={"restrictions": "鱼过敏"},
        workflow={"collected": {"restrictions": "大豆；没有其他忌口"}},
        provider="bailian", store=None, live_external=False, trace_steps=[], parent="meal-test",
    ))
    assert set(results[0]["arguments"]["exclusions"]) == {"鱼", "鸡肉", "大豆", "鹰嘴豆"}
    result = results[0]["result"]
    assert result["status"] == "no_valid_options" and "groups" not in result
    assert "缺少可用的蛋白质" in tool_answer(results)["answer"]


@pytest.mark.parametrize("exclusions, missing", [
    (["米", "红薯", "全麦"], ["主食"]),
    (["米", "红薯", "全麦", "鱼", "鸡", "豆", "西兰花", "胡萝卜", "菠菜"], ["主食", "蛋白质"]),
])
def test_meal_requires_a_staple_and_a_protein(exclusions, missing):
    result = function_tools.meal_suggestions(function_tools.MealArgs(exclusions=exclusions))
    assert result["status"] == "no_valid_options" and result["missing_groups"] == missing


def test_chat_meal_applies_saved_and_pending_restrictions_without_an_explicit_action(tmp_path):
    db = Store(tmp_path / "isolated.sqlite3")
    db.save_profile({**db.profile(), "restrictions": "对鱼过敏"})
    first = asyncio.run(run_chat(db, "制定饮食计划，我只吃素，不吃鹰嘴豆", "demo"))
    assert first["workflow"]["status"] == "waiting_information"

    run = asyncio.run(run_chat(db, "推荐晚餐", "demo"))
    meal = run["tool_results"][0]["result"]
    assert meal["status"] == "ok"
    assert next(group["foods"] for group in meal["groups"] if group["label"] == "蛋白质") == ["清蒸豆腐"]
