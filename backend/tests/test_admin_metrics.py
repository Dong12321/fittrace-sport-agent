import asyncio
import json
from collections import Counter
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import agent, intent, main
from backend.app.models import Profile
from backend.app.store import Store


def test_admin_metrics_records_provider_attempts_and_failed_runs(monkeypatch):
    main._auth_attempts.clear()
    admin, member = TestClient(main.app), TestClient(main.app)
    password = "test-password-123"
    admin_credentials = {"username": "metrics-admin", "password": password}
    admin_user = admin.post("/api/auth/register", json=admin_credentials).json()["user"]
    member_user = member.post("/api/auth/register", json={"username": "metrics-member", "password": password}).json()["user"]
    admin_store = Store(user_id=admin_user["id"])
    member_store = Store(user_id=member_user["id"])
    member_store.save_profile(Profile(goal="提升力量", equipment="徒手", injury_status="无伤痛").model_dump())

    monkeypatch.setenv("DASHSCOPE_API_KEY", "fixture-key")
    monkeypatch.setenv("BAILIAN_EMBEDDING_DIMENSIONS", "64")
    monkeypatch.setenv("BAILIAN_MODEL", "deepseek-v4.1-flash")
    monkeypatch.setenv("BAILIAN_FALLBACK_MODELS", "qwen3.8-flash")
    monkeypatch.setattr(agent, "classify_by_rules", lambda _: None)
    monkeypatch.setattr(intent, "classify_by_rules", lambda _: None)
    monkeypatch.setattr(intent, "_dense_cache", None)
    monkeypatch.setattr(intent, "_load_examples", lambda: [{"id": "example", "text": "offline reference",
                                                           "intent": "sport_qa", "secondary_intents": []}])
    embedding_queries = Counter()
    rag_batches = []

    def usage(prompt, completion):
        return {"prompt_tokens": prompt, "completion_tokens": completion, "total_tokens": prompt + completion}

    def answer(value, tokens):
        return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(value)}}],
                                         "usage": tokens})

    def handle(request):
        body = json.loads(request.content)
        if request.url.path.endswith("/embeddings"):
            texts = body["input"]
            if texts in (["primary alpha"], ["fallback omega"]):
                embedding_queries[texts[0]] += 1
                if texts == ["fallback omega"] and embedding_queries[texts[0]] == 2:
                    raise httpx.ConnectError("simulated network error", request=request)
            elif texts != ["offline reference"]:
                rag_batches.append(len(texts))
            vectors = [[0, 1] if text == "offline reference" else [1, 0] for text in texts]
            return httpx.Response(200, json={"data": [{"index": i, "embedding": vector + [0] * 62}
                                                      for i, vector in enumerate(vectors)], "usage": {"total_tokens": 2}})
        if "tools" in body:
            names = [("collect_user_information", "null"), ("prepare_training_plan", "{}")]
            if any(item["role"] == "tool" for item in body["messages"]):
                names = []
            calls = [{"function": {"name": name, "arguments": args}} for name, args in names]
            return httpx.Response(200, json={"choices": [{"message": {"tool_calls": calls}}], "usage": usage(4, 1)})
        payload = json.loads(body["messages"][-1]["content"])
        if body["response_format"]["type"] == "json_schema":
            primary = "plan_create" if payload["message"] == "primary alpha" else "sport_qa"
            return answer({"primary_intent": primary, "secondary_intents": [], "confidence": 0.95}, usage(3, 2))
        if payload["message"] == "fallback omega":
            return httpx.Response(401, json={"error": {"message": "private-provider-error"}})
        repair = "repair_instruction" in payload
        if not repair and body["model"] == "deepseek-v4.1-flash":
            return httpx.Response(429, json={"usage": usage(2, 0)})
        plan = {"title": "训练", "rationale": "练习基本动作", "sport": "fitness", "source_ids": [],
                "blocks": [{"name": "徒手深蹲", "minutes": 10 if repair else 45, "instructions": "控制动作"}]}
        return answer({"answer": "训练草稿", "plan": plan}, usage(9, 3) if repair else usage(8, 2))

    original_init = httpx.AsyncClient.__init__

    def mock_init(self, **kwargs):
        original_init(self, transport=httpx.MockTransport(handle), **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "__init__", mock_init)

    async def chat():
        success = await agent.run_chat(member_store, "primary alpha", "bailian", action="plan")
        with pytest.raises(agent.AgentRunError) as error:
            await agent.run_chat(admin_store, "fallback omega", "bailian")
        return success, admin_store.run(error.value.run_id)

    success, failure = asyncio.run(chat())
    assert success["draft_plan"]["total_minutes"] == 10
    assert failure["status"] == "failed"
    assert next(step["output"]["dense_mode"] for step in success["trace"] if step["node"] == "retrieve_context") == "bailian_embedding"
    assert next(step["output"]["dense_mode"] for step in failure["trace"] if step["node"] == "retrieve_context") == "local_lsa_fallback"
    assert len(rag_batches) > 0 and all(1 <= size <= 10 for size in rag_batches)
    assert embedding_queries == {"primary alpha": 2, "fallback omega": 2}
    assert "private-provider-error" not in json.dumps(failure)

    with admin_store.connection() as db:
        rows = [dict(row) for row in db.execute("SELECT * FROM llm_usage_ledger ORDER BY rowid")]
        for run, owner, duration in [(success, member_store, 100), (failure, admin_store, 300)]:
            assert run["trace_meta"]["duration_ms"] > 0
            assert all(row["user_id"] == owner.user_id for row in rows if row["run_id"] == run["run_id"])
            run["trace_meta"]["duration_ms"] = duration
            db.execute("UPDATE runs SET body=? WHERE id=?", (json.dumps(run), run["run_id"]))
    failures = [(row["stage"], row["status"], row["total_tokens"]) for row in rows if row["status"] != "ok"]
    assert failures == [("generate", "quota_or_rate_limit", 2), ("rag_embed", "network_error", 0),
                        ("generate", "request_rejected", 0)]
    assert all(row["duration_ms"] >= 0 and row["model"] and row["created_at"] for row in rows)

    path = "/api/admin/metrics"
    assert member.get(path).status_code == 403
    mobile = admin.post("/api/auth/mobile/login", json=admin_credentials).json()["token"]
    assert admin.get(path, headers={"Authorization": f"Bearer {mobile}"}).status_code == 403
    assert admin.get(path + "?days=0").status_code == 422
    assert admin.get(path + "?days=91").status_code == 422
    response = admin.get(path + "?days=7")
    assert response.is_success
    metrics = response.json()
    assert {key: metrics[key] for key in ("days", "total_runs", "completed_runs", "failed_runs", "error_rate")} == {
        "days": 7, "total_runs": 2, "completed_runs": 1, "failed_runs": 1, "error_rate": 0.5}
    assert metrics["latency_ms"] == {"p50": 200.0, "p95": 290.0, "avg": 200.0}
    assert metrics["intent_methods"] == {"model-fallback-v1": 2}
    assert metrics["tool_failures"] == 1 and metrics["fallback_count"] == 3
    rag_tokens = 2 * (len(rag_batches) + 1)
    assert metrics["tokens"] == {"prompt": 33, "completion": 11, "total": 50 + rag_tokens}
    assert {stage["stage"]: (stage["calls"], stage["failures"], stage["total_tokens"]) for stage in metrics["by_stage"]} == {
        "intent_embed": (3, 0, 6), "intent_model": (2, 0, 10), "rag_embed": (len(rag_batches) + 2, 1, rag_tokens),
        "tool_select": (2, 0, 10), "generate": (3, 2, 12), "repair": (1, 0, 12),
    }
    for stage in metrics["by_stage"]:
        durations = [row["duration_ms"] for row in rows if row["stage"] == stage["stage"]]
        assert stage["avg_duration_ms"] == pytest.approx(sum(durations) / len(durations), abs=0.0051)
    assert admin.get(path).json() == metrics
    assert len(admin.get(path + "?days=30").json()["daily"]) == 30


def test_metrics_window_with_historical_traces_and_empty_days(monkeypatch):
    import backend.app.store as store_module

    today = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
    monkeypatch.setattr(store_module, "now", today.isoformat)
    store = Store()
    assert store.metrics()["latency_ms"] == {"p50": None, "p95": None, "avg": None}
    for offset in (7, 6, 1):
        date = (today - timedelta(days=offset)).isoformat()
        monkeypatch.setattr(store_module, "now", lambda: date)
        store.save_run({"run_id": str(offset), "status": "completed", "trace_meta": {"start_ms": 100},
                        "trace": [{"node": "persist", "end_ms": 140}, {"node": "tool_delivery", "end_ms": 1000}]})
        store.record_usage([{"run_id": str(offset), "stage": "generate", "model": "test", "status": "ok", "total_tokens": offset}])
    monkeypatch.setattr(store_module, "now", today.isoformat)
    metrics = store.metrics()
    assert metrics["total_runs"] == 2 and metrics["tokens"]["total"] == 7
    assert metrics["latency_ms"] == {"p50": 40.0, "p95": 40.0, "avg": 40.0}
    assert metrics["daily"][0] == {"day": "2026-11-28", "runs": 1, "failed_runs": 0, "total_tokens": 6}
    assert metrics["daily"][-1] == {"day": "2026-12-04", "runs": 0, "failed_runs": 0, "total_tokens": 0}
