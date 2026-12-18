"""Black-box workflow checks with real local MCP, no paid inference."""
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
from app.main import app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "state.sqlite3"))
    from app.main import _auth_attempts
    _auth_attempts.clear()
    with TestClient(app) as connection:
        registered = connection.post("/api/auth/register", json={"username": "integration-admin", "password": "test-only-password-123"})
        assert registered.status_code == 200
        profile = connection.get("/api/state").json()["profile"]
        connection.put("/api/profile", json={**profile, "sport": "badminton", "goal": "提高步法稳定性", "equipment": "球拍与场地", "injury_status": "无伤痛"})
        yield connection


def draft(client, message="帮我安排一次30分钟训练"):
    response = client.post("/api/chat", json={"message": message, "provider": "demo"})
    assert response.status_code == 200, response.text
    result = response.json()
    assert result["draft_plan"], result
    return result


def test_full_workflow_real_mcp_and_persistence(client):
    health = client.get("/api/health").json()
    assert health["status"] == "ok"
    result = draft(client)
    plan = result["draft_plan"]
    assert sum(block["minutes"] for block in plan["blocks"]) == plan["total_minutes"] <= 30
    assert not any(block["requires_partner"] or block["requires_court"] for block in plan["blocks"])
    assert client.get("/api/state").json()["active_plan"] is None
    admin_runs = client.get("/api/admin/runs").json()
    assert any(node["node"] == "mcp_context" for node in admin_runs[0]["trace"])
    confirmed = client.post(f"/api/plans/{plan['id']}/confirm", json={"expected_version": 0})
    assert confirmed.status_code == 200, confirmed.text
    assert client.post(f"/api/plans/{plan['id']}/confirm", json={"expected_version": 0}).json()["id"] == plan["id"]
    recorded = client.post("/api/sessions", json={"idempotency_key": "integration-record-1", "minutes": 20, "difficulty": 6, "notes": "只完成20分钟"})
    assert recorded.status_code == 200, recorded.text
    state = client.get("/api/state").json()
    assert state["active_plan"]["id"] == plan["id"]
    assert len(state["sessions"]) == 1
    assert "trace" not in client.get(f"/api/runs/{result['run_id']}").json()
    adjusted = draft(client, "根据上次反馈调整计划，这次只有15分钟，也没有搭档和场地")
    assert adjusted["draft_plan"]["total_minutes"] <= 15
    assert adjusted["draft_plan"]["version"] == 2


def test_stale_draft_cannot_override_new_plan(client):
    old, new = draft(client)["draft_plan"], draft(client)["draft_plan"]
    assert client.post(f"/api/plans/{new['id']}/confirm", json={"expected_version": 0}).status_code == 200
    assert client.post(f"/api/plans/{old['id']}/confirm", json={"expected_version": 1}).status_code == 409
    assert client.get("/api/state").json()["active_plan"]["id"] == new["id"]


def test_idempotency_is_payload_sensitive(client):
    body = {"idempotency_key": "same-key-1234", "minutes": 10, "difficulty": 4, "notes": "测试"}
    first = client.post("/api/sessions", json=body)
    second = client.post("/api/sessions", json=body)
    assert first.status_code == second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    assert client.post("/api/sessions", json={**body, "minutes": 11}).status_code == 409
    assert len(client.get("/api/state").json()["sessions"]) == 1


def test_profile_changes_rechecked_on_confirmation(client):
    profile = client.get("/api/state").json()["profile"]
    client.put("/api/profile", json={**profile, "available_minutes": 60})
    plan = draft(client, "安排一次60分钟训练")["draft_plan"]
    client.put("/api/profile", json={**profile, "available_minutes": 10})
    assert client.post(f"/api/plans/{plan['id']}/confirm", json={"expected_version": 0}).status_code == 409


def test_input_and_origin_boundaries(client, monkeypatch):
    assert client.post("/api/chat", json={"message": " ", "provider": "demo"}).status_code == 422
    assert client.post("/api/sessions", json={"idempotency_key": "valid-key-123", "minutes": -1, "difficulty": 4, "notes": ""}).status_code == 422
    assert client.post("/api/chat", headers={"Origin": "https://unrelated.example"}, json={"message": "安排训练", "provider": "demo"}).status_code == 403
    private_origin = "http://10.77.241.1:8000"
    private_headers = {"Origin": private_origin, "Host": "10.77.241.1:8000"}
    assert client.get("/api/health", headers=private_headers).status_code == 403
    monkeypatch.setenv("SPORT_AGENT_WEB_ORIGIN", private_origin)
    assert client.get("/api/health", headers=private_headers).status_code == 200
    assert client.get("/api/health", headers={"Origin": private_origin}).status_code == 403
    assert client.get("/api/health", headers={**private_headers, "Origin": "https://unrelated.example"}).status_code == 403
    assert client.get("/api/not-a-real-route").status_code == 404


def test_knowledge_has_provenance_and_honest_mode(client):
    knowledge = client.get("/api/knowledge").json()
    assert knowledge["mode"]
    assert len(knowledge["documents"]) >= 8
    assert knowledge["chunks"]
    assert all(chunk["source"] for chunk in knowledge["chunks"])
    checked = {doc["id"] for doc in knowledge["documents"] if doc["verified"]}
    assert "BA-003" in checked
    assert {chunk["parent_id"] for chunk in knowledge["chunks"] if chunk["verified"]} == checked
    assert all(chunk["review_status"] == "source_checked" for chunk in knowledge["chunks"] if chunk["verified"])


def test_no_silent_fallback_when_bailian_fails(client, monkeypatch):
    import app.providers
    async def fail(_):
        raise app.providers.BailianError("fixture failure")
    monkeypatch.setattr(app.providers, "generate_bailian", fail)
    response = client.post("/api/chat", json={"message": "安排一次训练", "provider": "bailian"})
    assert response.status_code == 502
    assert client.get("/api/state").json()["active_plan"] is None
