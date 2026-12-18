"""Provider boundary checks; no real API calls or real credentials."""
import asyncio
import json
import sys
from pathlib import Path

import httpx
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from app import providers


@pytest.fixture
def config(monkeypatch, tmp_path):
    monkeypatch.setattr(providers, "_quota_until", {})
    monkeypatch.setenv("BAILIAN_INTENT_MODEL", "qwen3.8-flash")
    monkeypatch.setenv("SPORT_AGENT_CONFIG_FILE", str(tmp_path / "absent.env"))
    monkeypatch.setenv("DASHSCOPE_API_KEY", "test-secret-do-not-return")
    monkeypatch.setenv("BAILIAN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
    monkeypatch.setenv("BAILIAN_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("BAILIAN_FALLBACK_MODELS", "qwen3.8-flash")


def mock_client(monkeypatch, handler):
    real_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(providers.httpx, "AsyncClient", lambda **kwargs: real_client(transport=transport, **kwargs))


def success():
    return httpx.Response(200, json={"model": "provider-version", "choices": [{"finish_reason": "stop", "message": {"content": json.dumps({"answer": "训练记录已用于复盘，但没有自动确认计划。", "plan": None})}}], "usage": {"total_tokens": 40}})


def test_live_payload_json_mode_without_credentials_in_status(config, monkeypatch):
    requests = []
    def handler(request):
        requests.append(json.loads(request.content))
        assert request.headers["Authorization"] == "Bearer test-secret-do-not-return"
        return success()
    mock_client(monkeypatch, handler)
    result = asyncio.run(providers.generate_bailian({"message": "复盘", "intent": "progress_review"}))
    assert result["plan"] is None
    assert result["_provider"]["model"] == "deepseek-v4.1-flash"
    assert requests[0]["response_format"] == {"type": "json_object"}
    assert requests[0]["enable_thinking"] is False
    assert "test-secret-do-not-return" not in json.dumps(providers.bailian_status())


@pytest.mark.parametrize("status,code", [(429,"Throttling.AllocationQuota"), (403,"AllocationQuota.FreeTierOnly"), (503,"ServiceUnavailable"), (404,"ModelNotFound")])
def test_permitted_fallback_is_visible(config, monkeypatch, status, code):
    calls = []
    def handler(request):
        model = json.loads(request.content)["model"]
        calls.append(model)
        if len(calls) == 1:
            return httpx.Response(status, json={"error": {"code": code, "message": "raw-provider-sensitive-details"}})
        return success()
    mock_client(monkeypatch, handler)
    result = asyncio.run(providers.generate_bailian({"message": "怎么练卧推"}))
    assert calls == ["deepseek-v4.1-flash", "qwen3.8-flash"]
    assert result["_provider"]["model"] == "qwen3.8-flash"
    assert len(result["_provider"]["attempts"]) == 2
    assert "raw-provider-sensitive-details" not in json.dumps(result)


@pytest.mark.parametrize("status,code", [(401,"invalid_api_key"), (403,"Arrearage"), (403,"insufficient_quota"), (400,"InvalidParameter")])
def test_account_or_configuration_error_does_not_cycle_models(config, monkeypatch, status, code):
    calls = []
    def handler(request):
        calls.append(request)
        return httpx.Response(status, json={"error": {"code": code, "message": "test-secret-do-not-return"}})
    mock_client(monkeypatch, handler)
    with pytest.raises(providers.BailianError) as error:
        asyncio.run(providers.generate_bailian({"message": "安排训练"}))
    assert len(calls) == 1
    assert "test-secret-do-not-return" not in str(error.value)
    assert len(error.value.attempts) == 1


def test_invalid_output_never_returns_demo_or_parses_prose_as_json(config, monkeypatch):
    mock_client(monkeypatch, lambda _: httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"Here is your result: {not-json}"}}]}))
    with pytest.raises(providers.BailianError):
        asyncio.run(providers.generate_bailian({"message":"安排训练"}))


@pytest.mark.parametrize("arguments", [None, "null"])
def test_tool_selection_preserves_null_arguments_for_validation(config, monkeypatch, arguments):
    mock_client(monkeypatch, lambda _: httpx.Response(200, json={
        "choices": [{"message": {"tool_calls": [{"function": {"name": "get_training_trend", "arguments": arguments}}]}}],
    }))
    calls, _ = asyncio.run(providers.select_bailian_tools("看训练趋势", "fitness", []))
    assert calls == [{"name": "get_training_trend", "arguments": None}]


def test_teaching_accepts_answer_only_while_plan_contract_stays_strict(config, monkeypatch):
    mock_client(monkeypatch, lambda _: httpx.Response(200, json={
        "choices": [{"finish_reason": "stop", "message": {"content": '{"answer":"对照示范观察击球位置。"}'}}]
    }))
    reply = asyncio.run(providers.generate_bailian({"message": "高远球怎么练", "answer_style": "teaching"}))
    assert reply["answer"] == "对照示范观察击球位置。"
    assert reply["plan"] is None
    with pytest.raises(providers.BailianError):
        asyncio.run(providers.generate_bailian({"message": "安排训练"}))


def test_untrusted_endpoint_cannot_receive_provider_key(config, monkeypatch):
    monkeypatch.setenv("BAILIAN_BASE_URL", "https://unrelated.example/compatible-mode/v1")
    with pytest.raises(providers.BailianError):
        asyncio.run(providers.generate_bailian({"message":"hello"}))


def test_private_config_file_is_supported_without_environment_key(config, monkeypatch, tmp_path):
    monkeypatch.delenv("DASHSCOPE_API_KEY")
    path = tmp_path / "provider.env"
    path.write_text("DASHSCOPE_API_KEY=private-config-test\n", encoding="utf-8")
    monkeypatch.setenv("SPORT_AGENT_CONFIG_FILE", str(path))
    assert providers.bailian_status()["available"]
    assert "private-config-test" not in json.dumps(providers.bailian_status())


def test_intent_embeddings_batch_without_exposing_key(config, monkeypatch):
    requests = []
    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        assert request.url.path.endswith("/embeddings")
        return httpx.Response(200, json={"data": [{"index": index, "embedding": [float(index)] * 256} for index in range(len(body["input"]))]})
    mock_client(monkeypatch, handler)
    result = asyncio.run(providers.embed_intent_texts([f"sample-{index}" for index in range(11)]))
    assert [len(request["input"]) for request in requests] == [10, 1]
    assert result["model"] == "text-embedding-v4"
    assert len(result["vectors"]) == 11
    assert "test-secret-do-not-return" not in json.dumps(result)


def test_lightweight_intent_classifier_uses_fixed_schema(config, monkeypatch):
    captured = {}
    def handler(request):
        captured.update(json.loads(request.content))
        content = json.dumps({"primary_intent": "plan_adjust", "secondary_intents": ["training_record"], "confidence": 0.91})
        return httpx.Response(200, json={"choices": [{"message": {"content": content}}]})
    mock_client(monkeypatch, handler)
    result = asyncio.run(providers.classify_bailian_intent("记录今天训练并调整下次计划", "fitness"))
    assert result == {"primary_intent": "plan_adjust", "secondary_intents": ["training_record"], "confidence": 0.91, "model": "qwen3.8-flash"}
    assert captured["max_tokens"] == 180
    assert captured["enable_thinking"] is False
    assert captured["response_format"]["type"] == "json_schema"


@pytest.mark.parametrize("stage", ["intent", "tools", "generate"])
def test_free_quota_only_403_switches_model(config, monkeypatch, stage):
    models = []
    def handler(request):
        models.append(json.loads(request.content)["model"])
        if len(models) == 1:
            return httpx.Response(403, json={"error": {"code": "insufficient_quota", "message": "Free quota exhausted. To continue..."}})
        if stage == "generate":
            return success()
        content = json.dumps({"primary_intent": "sport_qa", "secondary_intents": [], "confidence": 0.9})
        return httpx.Response(200, json={"choices": [{"message": {"content": content, "tool_calls": [
            {"function": {"name": "get_training_trend", "arguments": "{}"}}]}}]})
    mock_client(monkeypatch, handler)
    if stage == "intent":
        assert asyncio.run(providers.classify_bailian_intent("测试"))["model"] == models[1]
    elif stage == "tools":
        calls, attempts = asyncio.run(providers.select_bailian_tools("趋势", "fitness", []))
        assert calls[0]["name"] == "get_training_trend" and attempts[0]["status"] == "quota_or_rate_limit"
    else:
        assert asyncio.run(providers.generate_bailian({"message": "测试"}))["_provider"]["model"] == models[1]
    assert len(set(models)) == len(models) == 2


def test_default_pool_excludes_legacy_models(config, monkeypatch):
    for key in ("BAILIAN_MODEL", "BAILIAN_FALLBACK_MODELS", "BAILIAN_INTENT_MODEL"):
        monkeypatch.delenv(key, raising=False)
    settings = providers._bailian_settings()
    assert settings["models"] == list(providers.DEFAULT_MODELS)
    assert settings["intent_model"] in settings["models"]
    assert "deepseek-v4.1-flash" not in settings["models"]


def test_free_exhaustion_skipped_across_stages_and_retried_after_expiry(config, monkeypatch):
    visited = []
    def handler(request):
        body = json.loads(request.content)
        visited.append(body["model"])
        if len(visited) == 1:
            return httpx.Response(403, json={"error": {"code": "AllocationQuota.FreeTierOnly"}})
        if body["response_format"]["type"] == "json_schema":
            decision = dict(primary_intent="sport_qa", secondary_intents=[], confidence=0.96)
            return httpx.Response(200, json={"choices":[{"message":{"content":json.dumps(decision)}}]})
        return success()
    mock_client(monkeypatch, handler)
    monkeypatch.setenv("BAILIAN_INTENT_MODEL", "deepseek-v4.1-flash")
    asyncio.run(providers.generate_bailian({"message": "测试"}))
    result = asyncio.run(providers.classify_bailian_intent("测试"))
    assert result["model"] == "qwen3.8-flash"
    asyncio.run(providers.generate_bailian({"message": "测试"}))
    assert visited == ["deepseek-v4.1-flash", "qwen3.8-flash", "qwen3.8-flash", "qwen3.8-flash"]
    settings = providers._bailian_settings()
    assert next(providers._candidates(dict(settings, key="another-test-key"))) == "deepseek-v4.1-flash"
    for key in list(providers._quota_until):
        providers._quota_until[key] = 0
    asyncio.run(providers.generate_bailian({"message": "测试"}))
    assert visited[-1] == "deepseek-v4.1-flash"


def test_all_free_limits_end_without_repeating_requests(config, monkeypatch):
    visited = []
    def handler(request):
        visited.append(json.loads(request.content)["model"])
        return httpx.Response(403, json={"error": {"code": "insufficient_quota", "message": "Free quota exhausted."}})
    mock_client(monkeypatch, handler)
    for _ in range(2):
        with pytest.raises(providers.BailianError, match="额度"):
            asyncio.run(providers.generate_bailian({"message":"测试"}))
    assert visited == ["deepseek-v4.1-flash","qwen3.8-flash"]
