from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from backend.app.main import app, _auth_attempts


def test_write_tool_requires_approval_is_owner_scoped_and_idempotent(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "tool.sqlite3"))
    _auth_attempts.clear()
    owner, other = TestClient(app), TestClient(app)
    for client, username in ((owner, "tool-owner"), (other, "tool-other")):
        assert client.post("/api/auth/register", json={"username": username, "password": "test-only-password-123"}).is_success
    proposal = owner.post("/api/chat", json={"message": "帮我记录今天训练了20分钟", "provider": "demo"}).json()
    assert proposal["tool_action"]["status"] == "pending"
    path = f"/api/chat/{proposal['run_id']}/tool"
    values = {"minutes": 20, "difficulty": 6, "notes": "测试"}
    assert owner.get("/api/state").json()["sessions"] == []
    assert owner.get(f"/api/runs/{proposal['run_id']}").json()["status"] == "waiting_tool"
    assert other.post(path + "/confirm", json=values).status_code == 404
    assert other.post(path + "/cancel").status_code == 404
    assert owner.post(path + "/confirm", json={**values, "difficulty": 0}).status_code == 422
    # Confirm and cancel race on one durable pending operation.
    with ThreadPoolExecutor(max_workers=2) as executor:
        confirming = executor.submit(owner.post, path + "/confirm", json=values)
        cancelling = executor.submit(owner.post, path + "/cancel")
        confirm, cancel = confirming.result(), cancelling.result()
    assert sorted([confirm.status_code, cancel.status_code]) == [200, 409]
    if confirm.is_success:
        assert owner.post(path + "/confirm", json=values).json()["tool_action"] == confirm.json()["tool_action"]
        assert owner.post(path + "/confirm", json={**values, "minutes": 21}).status_code == 409
    else:
        assert owner.post(path + "/cancel").is_success
    assert len(owner.get("/api/state").json()["sessions"]) == int(confirm.is_success)
    # A separate confirmation exercises the real MCP write even when cancellation won above.
    pending = owner.post("/api/chat", json={"message": "帮我记录今天训练了25分钟", "provider": "demo"}).json()
    result = owner.post(f"/api/chat/{pending['run_id']}/tool/confirm", json=values)
    assert result.is_success and result.json()["tool_action"]["status"] == "executed"
    run = next(run for run in owner.get("/api/admin/runs").json() if run["run_id"] == pending["run_id"])
    assert [step["node"] for step in run["trace"]][-2:] == ["tool_interrupt", "tool_execute"]
    assert len(owner.get("/api/state").json()["sessions"]) == 1 + int(confirm.is_success)


def test_recording_language_does_not_override_review_or_negation():
    from backend.app.intent import classify_by_rules, requests_training_write

    assert classify_by_rules("刚练了20分钟，帮我复盘一下").primary_intent == "progress_review"
    assert classify_by_rules("帮我记录今天练了20分钟，不要安排训练计划").primary_intent == "training_record"
    assert not requests_training_write("别帮我记录这次训练")
    assert not requests_training_write("我刚练了20分钟")
