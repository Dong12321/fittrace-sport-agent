import asyncio
import json
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.app import main, providers, streaming
from backend.app.store import Store


@pytest.fixture
def accounts(monkeypatch, tmp_path):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "unit.sqlite3"))
    monkeypatch.setenv("SPORT_AGENT_RUNTIME_DIR", str(tmp_path))
    main._auth_attempts.clear()
    main._chat_attempts.clear()
    return {"username": "my-account", "password": "only-for-this-test"}


def test_auth_window_survives_restart_and_shares_mobile_browser(accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_LOGIN_RPM", "2")
    monkeypatch.setenv("SPORT_AGENT_REGISTER_RPM", "1")
    with TestClient(main.app, client=("203.0.113.38", 80)) as client:
        assert client.post("/api/auth/register", json=accounts).is_success
        main._auth_attempts.clear()
        limit = client.post("/api/auth/register", json=dict(accounts, username="different"))
        assert limit.status_code == 429 and limit.headers["Retry-After"] == "60"
        bad = dict(accounts, username="MY-ACCOUNT", password="wrong-test-only")
        assert client.post("/api/auth/login", json=bad).status_code == 401
        assert client.post("/api/auth/mobile/login", json=bad).status_code == 401
    with TestClient(main.app, client=("203.0.113.39", 80)) as second:
        result = second.post("/api/auth/login", json=accounts)
        assert result.status_code == 401 and result.headers["Retry-After"] == "60"
        with Store().connection() as conn:
            assert not any("account" in r[0] for r in conn.execute("SELECT bucket FROM auth_window"))
            conn.execute("UPDATE auth_window SET at=at-61")
        assert second.post("/api/auth/login", json=accounts).is_success


def test_invalid_auth_body_also_counts_before_validation(accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_AUTH_RPM", "2")
    with TestClient(main.app) as client:
        for path in ("login", "register"):
            assert client.post("/api/auth/" + path, json={}).status_code == 422
        assert client.post("/api/auth/mobile/login", json={}).status_code == 429


def test_model_reservation_is_atomic_across_accounts(accounts):
    stores = [Store(user_id=str(i)) for i in range(4)]
    with ThreadPoolExecutor(max_workers=8) as workers:
        used = list(workers.map(lambda i: stores[i % 4].model_budget(3, 7, reserve=True), range(32)))
    assert sum(used) == 7
    with stores[0].connection() as conn:
        counts = dict(conn.execute("SELECT bucket,used FROM model_requests"))
        assert counts.pop("site") == sum(counts.values()) == 7
        assert max(counts.values()) <= 3


def test_chat_json_and_stream_share_admission_and_public_response(accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_SITE_MODEL_CALLS", "1")
    async def fake(db, *args, **kwargs):
        streaming.current.get().progress("正在查找资料")
        await providers._reserve_request({})
        return dict(answer="已核对", trace=["private"], context_snapshot={"secret": True})
    monkeypatch.setattr(main, "run_chat", fake)
    with TestClient(main.app) as client:
        route = "/api/chat/stream"
        assert client.post(route, json={"message": "测试"}).status_code == 401
        client.post("/api/auth/register", json=accounts).raise_for_status()
        response = client.post(route, json={"message": "测试"})
        assert response.headers["Content-Type"].startswith("text/event-stream")
        assert response.headers["X-Accel-Buffering"] == "no"
        assert response.text.index("event: progress") < response.text.index("event: done")
        assert "private" not in response.text and "secret" not in response.text
        for path in [route, "/api/chat"]:
            assert client.post(path, json={"message": "下一条"}).status_code == 429


def test_stream_failure_has_no_success_event(accounts, monkeypatch):
    async def fail(*args, **kwargs):
        raise RuntimeError("sensitive")
    monkeypatch.setattr(main, "run_chat", fail)
    with TestClient(main.app) as client:
        client.post("/api/auth/register", json=accounts).raise_for_status()
        r = client.post("/api/chat/stream", json={"message": "断开"})
        assert "event: error" in r.text and "event: done" not in r.text and "sensitive" not in r.text


def test_real_incremental_provider_protocol_and_usage(accounts):
    async def check():
        gate = asyncio.Event()
        async def send(request):
            assert json.loads(request.content)["stream"] is True
            return httpx.Response(200, content=parts(), headers={"Content-Type": "text/event-stream"})

        async def parts():
            for i, text in enumerate(['{"answer":"起始文字', '，后续文字"}']):
                if i:
                    await gate.wait()
                frame = {"choices": [{"delta": {"content": text, "reasoning_content": "private"},
                                     "finish_reason": "stop" if i else None}]}
                yield ("data: " + json.dumps(frame) + "\r\n\r\n").encode()
            yield b'data: {"choices":[],"usage":{"total_tokens":18}}\n\ndata: [DONE]\n\n'

        async with httpx.AsyncClient(transport=httpx.MockTransport(send)) as client:
            st = streaming.ChatStream()
            attempt = {}
            with providers.model_budget(Store(), 1, 1):
                job = asyncio.create_task(providers._stream_post(client, "https://unit.invalid", {},
                                                                 {}, attempt, {}, st, 5))
                event = await asyncio.wait_for(st.queue.get(), 3)
                assert event == ("delta", {"text": "起始文字"}) and not job.done()
                gate.set()
                await job
                assert attempt["usage"]["total_tokens"] == 18
                assert st.text == "起始文字，后续文字"
                with pytest.raises(providers.BailianError):
                    await providers._post(client, "https://unit.invalid", {}, {}, {})
    asyncio.run(check())


def test_no_raw_plan_or_action_claim_in_stream():
    st = streaming.ChatStream()
    for frame in ['{"plan":{"answer":"secret"}}', '{"answer":"已经帮你确认计划"}',
                  '{"plan":{"title":"bad"},"answer":"准备草稿"}']:
        st.preview(frame, [])
    assert st.queue.empty()
