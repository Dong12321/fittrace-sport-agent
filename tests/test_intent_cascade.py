import asyncio
from dataclasses import asdict

import backend.app.intent as intent_module
from backend.app.intent import IntentResult, classify_intent


def classify(message, model_classifier=None, embedder=None):
    return asyncio.run(classify_intent(
        message,
        model_classifier=model_classifier,
        embedder=embedder,
        allow_remote=False,
    ))


def test_high_precision_safety_rule_wins_without_model():
    called = False

    async def model_classifier(_message):
        nonlocal called
        called = True
        return {"primary_intent": "sport_qa", "confidence": 0.99}

    result = classify("我现在膝盖疼而且有点肿，今天还能练腿吗", model_classifier)

    assert result.primary_intent == "safety"
    assert result.method == "rules-v2"
    assert result.confidence >= 0.95
    assert result.matched_id
    assert called is False


def test_negated_injury_does_not_trigger_safety():
    result = classify("我没有受伤，帮我安排一套30分钟的羽毛球训练")

    assert result.primary_intent == "plan_create"
    assert result.method == "rules-v2"


def test_semantic_example_handles_paraphrase_without_plan_keywords(tmp_path, monkeypatch):
    query = "明天下班后我想照着一套完整流程练下来"

    async def fake_embedder(texts):
        target = {query, "给我一套胸部训练流程"}
        return {
            "model": "fake-embedding",
            "dimensions": 2,
            "vectors": [[1.0, 0.0] if text in target else [0.0, 1.0] for text in texts],
        }

    monkeypatch.setenv("SPORT_AGENT_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setattr(intent_module, "_dense_cache", None)
    result = classify(query, embedder=fake_embedder)

    assert result.primary_intent == "plan_create"
    assert result.method == "semantic-dense-v1"
    assert 0.0 <= result.confidence <= 1.0
    assert result.matched_id


def test_low_confidence_semantics_uses_model_fallback():
    calls = []

    async def model_classifier(message):
        calls.append(message)
        return {
            "primary_intent": "progress_review",
            "secondary_intents": [],
            "confidence": 0.88,
            "model": "qwen3.8-flash",
        }

    result = classify("帮我看看这段时间到底有没有变好，别只看单次表现", model_classifier)

    assert calls
    assert result.primary_intent == "progress_review"
    assert result.method == "model-fallback-v1"
    assert result.matched_id == "model:qwen3.8-flash"
    assert result.confidence == 0.88


def test_model_failure_degrades_to_clarification():
    async def unavailable(_message):
        raise TimeoutError("provider unavailable")

    result = classify("就按上回那个弄一下", unavailable)

    assert result.primary_intent == "clarify"
    assert result.method == "safe-fallback-v1"
    assert result.confidence == 0.35
    assert any(stage.get("layer") == "model" and stage.get("status") == "unavailable" for stage in result.stages)


def test_record_and_adjust_are_preserved_as_multiple_intents():
    result = classify("记录我今天练了25分钟，然后把下次计划调整成20分钟")

    assert result.primary_intent == "plan_adjust"
    assert "training_record" in result.secondary_intents
    assert result.method == "rules-v2"


def test_intent_result_exposes_safe_trace_metadata():
    result = classify("卧推时肩胛骨应该怎么放")
    metadata = asdict(result)

    assert metadata["primary_intent"] == result.primary_intent
    assert metadata["secondary_intents"] == result.secondary_intents
    assert metadata["method"] == result.method
    assert metadata["confidence"] == result.confidence
    assert "matched_id" in metadata
    assert "reasoning" not in metadata
    assert "prompt" not in metadata
    assert "api_key" not in metadata


def test_invalid_model_intent_is_not_accepted():
    async def invalid(_message):
        return {"primary_intent": "delete_everything", "confidence": 1.0}

    result = classify("阿布拉卡达布拉", invalid)

    assert isinstance(result, IntentResult)
    assert result.primary_intent == "clarify"
    assert result.method == "safe-fallback-v1"
