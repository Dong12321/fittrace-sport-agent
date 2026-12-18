"""Cross-module acceptance checks for multi-user learning and feedback."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "backend"))
from app.main import app, _auth_attempts


def complete_profile(client):
    profile = client.get("/api/state").json()["profile"]
    response = client.put("/api/profile", json={**profile, "goal": "提升基本体能", "equipment": "徒手和弹力带", "injury_status": "无伤痛"})
    assert response.status_code == 200, response.text


@pytest.fixture
def accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "v2.sqlite3"))
    _auth_attempts.clear()
    admin, member = TestClient(app), TestClient(app)
    for client, name in ((admin, "v2-owner"), (member, "v2-member")):
        response = client.post("/api/auth/register", json={"username":name,"password":"test-only-password-123"})
        assert response.status_code == 200, response.text
    return admin, member


def test_parallel_mcp_context_never_crosses_accounts_or_sports(accounts):
    admin, member = accounts
    admin.put("/api/profile/sport", json={"sport":"fitness"})
    member.put("/api/profile/sport", json={"sport":"basketball"})
    complete_profile(admin)
    complete_profile(member)
    def chat(client):
        return client.post("/api/chat", json={"message":"帮我安排20分钟训练","provider":"demo"})
    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = list(executor.map(chat, (admin, member)))
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert first.json()["draft_plan"]["sport"] == "fitness"
    assert second.json()["draft_plan"]["sport"] == "basketball"
    assert member.get(f"/api/runs/{first.json()['run_id']}").status_code == 404
    assert admin.get(f"/api/runs/{second.json()['run_id']}").status_code == 404


def test_training_feedback_enters_model_context_and_history_is_private(accounts, monkeypatch):
    from app import providers
    admin, member = accounts
    admin.put("/api/profile/sport", json={"sport":"fitness"})
    record = admin.post("/api/sessions", json={"idempotency_key":"feedback-context-1","minutes":25,"difficulty":7,"completion_percent":65,"pain":"discomfort","pain_location":"肩部","notes":"动作后半段不稳定","exercises":[{"name":"卧推","sets":[{"weight_kg":50,"reps":5}]}]})
    assert record.status_code == 200, record.text
    captured=[]
    async def generate(payload):
        captured.append(payload)
        return {"answer":"根据你提交的反馈，先复盘完成情况与身体感受。","plan":None,"_provider":{"model":"test-model","attempts":[{"model":"test-model","status":"ok"}]}}
    monkeypatch.setattr(providers,"generate_bailian",generate)
    async def select(message, sport, definitions, observations=None):
        return [], []
    monkeypatch.setattr(providers,"select_bailian_tools",select)
    first=admin.post("/api/chat",json={"message":"总结最近训练进展","provider":"bailian"})
    second=admin.post("/api/chat",json={"message":"具体解释一下刚才的建议","provider":"bailian"})
    assert first.status_code == second.status_code == 200, (first.text, second.text)
    assert captured[0]["sessions"][0]["pain"] == "discomfort"
    assert captured[0]["sessions"][0]["completion_percent"] == 65
    assert captured[0]["sessions"][0]["exercises"][0]["sets"][0]["weight_kg"] == 50
    assert captured[1]["history"][-1]["message"] == "总结最近训练进展"
    assert member.get("/api/state").json()["sessions"] == []
    assert member.get("/api/admin/runs").status_code == 403
    assert "trace" not in first.json()
    trace=admin.get("/api/admin/runs").json()[0]["trace"]
    assert any(t["node"]=="generate" and t["output"].get("model")=="test-model" for t in trace)


def test_complete_learning_document_and_fitness_sources(accounts):
    admin, member=accounts
    member.put("/api/profile/sport",json={"sport":"fitness"})
    catalogue=member.get("/api/knowledge").json()
    fitness=[d for d in catalogue["documents"] if d["sport"]=="fitness"]
    assert len(fitness)>=4
    assert all(d["category"] and d["source_url"].startswith("https://") for d in fitness)
    document=member.get(f"/api/knowledge/{fitness[0]['id']}").json()
    assert document["body"].count("## ") >= 3
    assert document["verified"] == fitness[0]["verified"]
    assert document["review_status"] == fitness[0]["review_status"]
    answer=member.post("/api/chat",json={"message":"热量缺口是什么意思，如何记录饮食和体重趋势","provider":"demo"})
    assert answer.status_code==200,answer.text
    assert answer.json()["evidence"]
    assert all(e["parent_id"].startswith("FT-") and e["source_url"] for e in answer.json()["evidence"])


def test_sport_plan_versions_and_match_records_do_not_mix(accounts):
    admin, member=accounts
    def create_and_confirm(sport):
        admin.put("/api/profile/sport",json={"sport":sport})
        complete_profile(admin)
        result=admin.post("/api/chat",json={"message":"安排20分钟训练","provider":"demo"})
        assert result.status_code==200,result.text
        plan=result.json()["draft_plan"]
        response=admin.post(f"/api/plans/{plan['id']}/confirm",json={"expected_version":0})
        assert response.status_code==200,response.text
        return plan
    fitness=create_and_confirm("fitness")
    badminton=create_and_confirm("badminton")
    assert fitness["version"]==badminton["version"]==1
    record=admin.post("/api/sessions",json={"idempotency_key":"badminton-match-1","sport":"badminton","session_type":"match","minutes":45,"difficulty":6,"completion_percent":90,"wins":2,"losses":1,"pain":"none"})
    assert record.status_code==200,record.text
    assert admin.get("/api/growth").json()["matches"][0]["wins"]==2
    admin.put("/api/profile/sport",json={"sport":"fitness"})
    state=admin.get("/api/state").json()
    assert state["active_plan"]["id"]==fitness["id"]
    assert state["growth"]["matches"]==[]


def test_admin_model_settings_never_expose_key(accounts, monkeypatch):
    admin, member=accounts
    monkeypatch.setenv("DASHSCOPE_API_KEY","v2-secret-only-for-test")
    response=admin.get("/api/admin/models")
    assert response.status_code==200
    assert response.json()["model"]=="deepseek-v4.1-flash-1214"
    assert response.json()["fallback_models"]==["qwen4-35b-a3b","deepseek-v4.1-flash-1017","qwen4-max"]
    assert response.json()["intent_model"]=="qwen4-35b-a3b"
    assert "v2-secret-only-for-test" not in response.text
    assert member.get("/api/admin/models").status_code==403
    assert TestClient(app).get("/api/equipment").status_code==401
