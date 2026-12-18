import re
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from backend.app import main


PASSWORD = "tests-only-password"
INVITES = "/api/admin/invites"


@pytest.fixture
def isolated_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "accounts.sqlite3"))
    monkeypatch.delenv("SPORT_AGENT_INVITE_ONLY", raising=False)
    monkeypatch.delenv("SPORT_AGENT_INVITE_CODE", raising=False)
    main._auth_attempts.clear()
    main._chat_attempts.clear()


def register(client, username, **fields):
    return client.post("/api/auth/register", json={"username": username, "password": PASSWORD, **fields})


def test_one_time_invite_is_atomic_under_concurrent_registrations(isolated_accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_INVITE_ONLY", "1")
    with TestClient(main.app) as admin:
        assert admin.get("/api/auth/me").json()["invite_required"] is False
        assert register(admin, "owner").json()["user"]["role"] == "admin"
        assert admin.get("/api/auth/me").json()["invite_required"] is True
        invite = admin.post(INVITES, json={"label": "共享测试", "expires_days": None}).json()
        assert re.fullmatch(r"[A-HJ-NP-Z2-9]{12}", invite["code"])
        assert invite["label"] == "共享测试" and invite["expires_at"] is None
        assert register(TestClient(main.app), "guest").status_code == 403
        assert register(TestClient(main.app), "OWNER", invite_code=invite["code"]).status_code == 409
        assert admin.get(INVITES).json()[0]["used_count"] == 0

        barrier = Barrier(2)

        def redeem(name):
            with TestClient(main.app) as guest:
                barrier.wait(timeout=10)
                return register(guest, name, invite_code=invite["code"]).status_code

        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(redeem, ("guest-a", "guest-b"))) == [200, 403]
        assert register(TestClient(main.app), "guest-c", invite_code=invite["code"]).status_code == 403
        assert admin.get(INVITES).json()[0]["used_count"] == 1


@pytest.mark.parametrize("flag", ["TRUE", "YeS"])
def test_invite_flag_is_case_insensitive(isolated_accounts, monkeypatch, flag):
    monkeypatch.setenv("SPORT_AGENT_INVITE_ONLY", flag)
    admin = TestClient(main.app)
    assert register(admin, "owner").is_success
    assert admin.get("/api/auth/me").json()["invite_required"] is True
    assert register(TestClient(main.app), "guest").status_code == 403


def test_invite_permissions_expiry_revocation_and_strict_payloads(isolated_accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_INVITE_CODE", "静态口令-测试")
    admin, member, anon = (TestClient(main.app) for _ in range(3))
    assert register(admin, "owner").is_success
    assert member.get("/api/auth/me").json()["invite_required"] is True
    assert register(member, "member", invite_code="wrong").status_code == 403
    assert register(member, "member", invite_code="静态口令-测试").is_success
    assert anon.get(INVITES).status_code == 401
    first = admin.post(INVITES, json={"label": "临时", "max_uses": 2})
    assert first.status_code == 201 and first.headers["Cache-Control"] == "no-store"
    expired = admin.post(INVITES, json={"expires_days": 1}).json()["code"]
    revoked = first.json()["code"]
    with main.store().connection() as db:
        db.execute("UPDATE invite_codes SET expires_at=? WHERE code=?", (time.time() - 1, expired))
    assert [row["code"] for row in admin.get(INVITES).json()] == [expired, revoked]
    credentials = {"username": "owner", "password": PASSWORD}
    token = anon.post("/api/auth/mobile/login", json=credentials).json()["token"]
    for caller, headers in ((member, {}), (admin, {"Authorization": f"Bearer {token}"})):
        assert caller.get(INVITES, headers=headers).status_code == 403
        assert caller.post(INVITES, json={}, headers=headers).status_code == 403
        assert caller.delete(f"{INVITES}/{revoked}", headers=headers).status_code == 403
    assert register(TestClient(main.app), "shared", invite_code=revoked).is_success
    assert next(row for row in admin.get(INVITES).json() if row["code"] == revoked)["used_count"] == 1
    assert admin.delete(f"{INVITES}/{revoked}").is_success
    for invalid_code in (expired, revoked):
        assert register(anon, "blocked", invite_code=invalid_code).status_code == 403
    for invalid in ({"label": "字" * 61}, {"max_uses": 101}, {"expires_days": 0}, {"extra": True}):
        assert admin.post(INVITES, json=invalid).status_code == 422
    for path in ("/api/auth/login", "/api/auth/mobile/login"):
        assert anon.post(path, json={**credentials, "invite_code": "extra"}).status_code == 422


def test_auth_rate_limit_uses_proxy_headers_only_from_loopback(isolated_accounts, monkeypatch):
    monkeypatch.setattr(main.Store, "authenticate", lambda *_: None)
    credentials = {"username": "unknown", "password": PASSWORD}
    route = "/api/auth/login"
    with TestClient(main.app, client=("127.0.0.1", 8080)) as proxy:
        for _ in range(30):
            assert proxy.post(route, json=credentials, headers={"X-Real-IP": " 198.51.100.1 "}).status_code == 401
        assert proxy.post(route, json=credentials, headers={"X-Real-IP": "198.51.100.1"}).status_code == 429
        assert proxy.post(route, json=credentials, headers={"X-Real-IP": "198.51.100.2",
                                                           "X-Forwarded-For": "198.51.100.1"}).status_code == 401
        assert proxy.post(route, json=credentials, headers={"X-Forwarded-For": "198.51.100.1, 127.0.0.1"}).status_code == 429
    with TestClient(main.app, client=("203.0.113.5", 8080)) as direct:
        for n in range(30):
            assert direct.post(route, json=credentials, headers={"X-Real-IP": f"192.0.2.{n}"}).status_code == 401
        assert direct.post(route, json=credentials, headers={"X-Forwarded-For": "192.0.2.100"}).status_code == 429


def test_chat_rpm_is_per_user_and_expires_after_sixty_seconds(isolated_accounts, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(main, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setenv("SPORT_AGENT_CHAT_RPM", "2")

    async def reply(*args, **kwargs):
        return {"answer": "测试"}

    monkeypatch.setattr(main, "run_chat", reply)
    first, second = TestClient(main.app), TestClient(main.app)
    assert register(first, "owner").is_success
    assert register(second, "member").is_success
    body = {"message": "测试对话", "provider": "demo"}
    for _ in range(2):
        assert first.post("/api/chat", json=body).is_success
    limited = first.post("/api/chat", json=body)
    assert limited.status_code == 429 and "对话请求过于频繁" in limited.json()["detail"]
    assert second.post("/api/chat", json=body).is_success
    clock[0] += 60
    assert first.post("/api/chat", json=body).is_success


def test_daily_chat_quota_is_atomic_and_only_counts_member_bailian(isolated_accounts, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DAILY_CHAT_LIMIT", "1")
    seen = []

    async def reply(db, message, provider, knowledge_mode, *, action):
        seen.append((db.user_id, provider))
        return {"answer": "测试"}

    monkeypatch.setattr(main, "run_chat", reply)
    admin, member = TestClient(main.app), TestClient(main.app)
    admin_id = register(admin, "owner").json()["user"]["id"]
    member_id = register(member, "member").json()["user"]["id"]
    body = {"message": "测试对话", "provider": "bailian"}
    barrier = Barrier(2)

    def ask(_):
        with TestClient(main.app, cookies=member.cookies) as client:
            barrier.wait(timeout=10)
            return client.post("/api/chat", json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(ask, range(2)))
    assert sorted(result.status_code for result in results) == [200, 429]
    assert "今日 AI 对话次数已达上限" in next(result for result in results if result.status_code == 429).json()["detail"]
    for _ in range(2):
        assert admin.post("/api/chat", json=body).is_success
        assert member.post("/api/chat", json={**body, "provider": "demo"}).is_success
    assert seen.count((member_id, "bailian")) == 1
    assert seen.count((member_id, "demo")) == seen.count((admin_id, "bailian")) == 2
    monkeypatch.setenv("SPORT_AGENT_DAILY_CHAT_LIMIT", "0")
    assert member.post("/api/chat", json=body).is_success
