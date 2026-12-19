import asyncio

from fastapi.testclient import TestClient

from backend.app import function_tools, providers
from backend.app.main import _auth_attempts, app


def test_function_calls_use_validated_arguments_and_owner_scope(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "state.sqlite3"))
    _auth_attempts.clear()
    alice, bob = TestClient(app), TestClient(app)
    for client, name in ((alice, "tool-admin"), (bob, "tool-user")):
        assert client.post("/api/auth/register", json={"username": name, "password": "only-for-tests"}).is_success

    for client, weight in ((alice, 60), (bob, 80)):
        saved = client.post("/api/sessions", json={
            "idempotency_key": "this-is-one-record", "minutes": 40, "difficulty": 5,
            "exercises": [{"name": "杠铃卧推", "sets": [{"weight_kg": weight, "reps": 5}]}],
        })
        assert saved.is_success

    async def select(message, sport, definitions, observations=None):
        assert sport == "fitness"
        assert [item["function"]["name"] for item in definitions] == ["get_training_trend"]
        return ([] if observations else [{"name": "get_training_trend", "arguments": {"days": 28, "exercise": "卧推"}}]), []

    monkeypatch.setattr(providers, "select_bailian_tools", select)
    result = alice.post("/api/chat", json={"message": "根据最近反馈复盘训练", "action": "trend"})
    assert result.is_success
    run = result.json()
    assert [p["weight_kg"] for p in run["tool_results"][0]["result"]["points"]] == [60]
    assert "trace" not in run and "trace_meta" not in run
    assert bob.get("/api/admin/evaluation-cases").status_code == 403
    stored = next(item for item in alice.get("/api/admin/runs").json() if item["run_id"] == run["run_id"])
    spans = {step["span_id"]: step for step in stored["trace"]}
    call = next(step for step in spans.values() if step["node"] == "tool_call")
    assert spans[call["parent_span_id"]]["node"] == "tool_select"
    assert call["input"]["selected_by"] == "model" and call["input"]["arguments"]["days"] == 28

    response = alice.post("/api/admin/evaluation-batches", json={"case_id": "rewrite-follow-up"})
    assert response.status_code == 201
    report = response.json()
    assert report["passed_count"] == 1
    assert alice.get("/api/admin/evaluation-batches/" + report["id"]).json() == report
    assert len(alice.get("/api/state").json()["sessions"]) == 1


def test_external_video_request_uses_public_keywords_and_verified_video_ids(monkeypatch):
    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"code": 0, "data": {"result": [
                {"bvid": "BV1aN411b7Ci", "title": "<em>卧推</em>动作教学", "author": "样例"},
                {"bvid": "javascript:alert(1)", "title": "卧推教学"},
                {"bvid": "BV1Pg4y1A72z", "title": "校园卧推比赛趣闻"},
            ]}}

    class Client:
        def __init__(self, **kwargs):
            assert kwargs["follow_redirects"] is False

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return None

        async def get(self, url, **kwargs):
            assert url == "https://api.bilibili.com/x/web-interface/search/type"
            assert kwargs["params"]["keyword"] == "健身 卧推 教学"
            return Response()

    monkeypatch.setattr(function_tools.httpx, "AsyncClient", Client)
    data = asyncio.run(function_tools.search_videos("fitness", "卧推 某用户的私人记录", True))
    assert data["status"] == "ok"
    assert data["items"] == [{"title": "卧推动作教学", "author": "样例",
                              "url": "https://www.bilibili.com/video/BV1aN411b7Ci/"}]
