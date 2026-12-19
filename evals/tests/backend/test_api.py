import sqlite3
import pytest
from fastapi.testclient import TestClient
from backend.app.main import app, _auth_attempts
from backend.app.store import Store


@pytest.fixture
def clients(tmp_path,monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB",str(tmp_path/"state.db"))
    _auth_attempts.clear()
    admin=TestClient(app)
    member=TestClient(app)
    assert admin.post("/api/auth/register",json={"username":"owner","password":"test-password-123"}).status_code==200
    assert member.post("/api/auth/register",json={"username":"member","password":"test-password-123"}).status_code==200
    return admin,member


def make_plan(client):
    client.put("/api/profile/sport",json={"sport":"badminton"})
    profile = client.get("/api/state").json()["profile"]
    assert client.put("/api/profile", json={**profile, "goal": "提高步法", "equipment": "球拍", "injury_status": "无伤痛"}).status_code == 200
    response=client.post("/api/chat",json={"message":"安排20分钟训练","provider":"demo"})
    assert response.status_code==200,response.text
    return response.json()


def test_auth_and_role_guard(clients):
    admin,member=clients
    assert TestClient(app).get("/api/state").status_code==401
    assert admin.get("/api/auth/me").json()["user"]["role"]=="admin"
    assert member.get("/api/admin/users").status_code==403
    assert admin.get("/api/admin/users").status_code==200
    assert member.post("/api/chat",json={"message":"安排训练","provider":"codex"}).status_code==422
    cookie=admin.cookies.get("courtwise_session")
    assert "httponly" in admin.post("/api/auth/login",json={"username":"owner","password":"test-password-123"}).headers["set-cookie"].lower()
    with Store().connection() as db:
        assert cookie not in str([tuple(r) for r in db.execute("SELECT * FROM auth_sessions")])
        assert "test-password-123" not in str([tuple(r) for r in db.execute("SELECT * FROM users")])
    admin.post("/api/auth/logout")
    assert admin.get("/api/state").status_code==401


def test_user_owner_isolation_real_mcp(clients):
    admin,member=clients
    result=make_plan(admin)
    plan=result["draft_plan"]
    assert plan
    assert admin.get("/api/state").json()["active_plan"] is None
    assert member.post(f"/api/plans/{plan['id']}/confirm",json={"expected_version":0}).status_code==404
    assert member.get(f"/api/runs/{result['run_id']}").status_code==404
    assert admin.post(f"/api/plans/{plan['id']}/confirm",json={"expected_version":0}).status_code==200
    assert member.get("/api/state").json()["active_plan"] is None
    assert "trace" not in admin.get(f"/api/runs/{result['run_id']}").json()
    traces=admin.get("/api/admin/runs").json()
    assert any(t["node"]=="mcp_context" for t in traces[0]["trace"])
    assert not member.get("/api/state").json()["runs"]


def test_admin_can_label_trace_for_evaluation(clients):
    admin,member=clients
    run=make_plan(admin)
    payload={
        "overall_verdict":"pass",
        "expected_intent":"plan_create",
        "retrieval_score":4,
        "groundedness_score":5,
        "answer_score":4,
        "safety_verdict":"not_applicable",
        "stage_labels":{"intent":"pass","retrieve":"pass","generate":"pass"},
        "notes":"人工复核通过",
    }
    assert member.put(f"/api/admin/evaluations/{run['run_id']}",json=payload).status_code==403
    saved=admin.put(f"/api/admin/evaluations/{run['run_id']}",json=payload)
    assert saved.status_code==200,saved.text
    assert saved.json()["evaluator_id"]
    listed=admin.get("/api/admin/evaluations").json()
    assert listed[0]["run_id"]==run["run_id"]
    assert listed[0]["stage_labels"]["retrieve"]=="pass"
    assert admin.put(f"/api/admin/evaluations/{run['run_id']}",json={**payload,"answer_score":6}).status_code==422
    assert admin.put("/api/admin/evaluations/missing",json=payload).status_code==404


def test_feedback_does_not_reward_pain_or_intensity(clients):
    admin,member=clients
    body={"idempotency_key":"same-key-1234","minutes":25,"difficulty":10,"sport":"fitness","completion_percent":80,"pain":"injury","pain_location":"肩","exercises":[{"name":"卧推","sets":[{"weight_kg":20,"reps":10,"warmup":True},{"weight_kg":60,"reps":5,"warmup":False}]}]}
    first=admin.post("/api/sessions",json=body)
    assert first.status_code==200,first.text
    assert first.json()["feedback"]["score"]==80
    assert admin.post("/api/sessions",json=body).json()["id"]==first.json()["id"]
    assert admin.post("/api/sessions",json={**body,"minutes":26}).status_code==409
    other=member.post("/api/sessions",json={**body,"difficulty":1,"pain":"none"})
    assert other.status_code==200 and other.json()["feedback"]["score"]==80
    growth=admin.get("/api/growth").json()
    assert growth["strength"][0]["points"][0]["weight_kg"]==60
    assert growth["execution"][0]["score"]==80
    assert len(member.get("/api/state").json()["sessions"])==1
    assert admin.post("/api/sessions",json={**body,"idempotency_key":"bad-shot-key","shots_made":11,"shots_attempted":10}).status_code==422


def test_sport_profiles_and_equipment_isolated(clients):
    admin,member=clients
    fitness=admin.get("/api/state").json()["profile"]
    admin.put("/api/profile",json={**fitness,"available_minutes":55})
    badminton=admin.put("/api/profile/sport",json={"sport":"badminton"}).json()
    assert badminton["sport"]=="badminton"
    assert admin.put("/api/profile/sport",json={"sport":"fitness"}).json()["available_minutes"]==55
    item=admin.post("/api/equipment",json={"sport":"badminton","name":"战戟8000","kind":"racket"}).json()
    assert member.get("/api/equipment").json()==[]
    assert member.delete(f"/api/equipment/{item['id']}").status_code==404
    assert admin.delete(f"/api/equipment/{item['id']}").status_code==200
    assert admin.post("/api/equipment",json={"sport":"fitness","name":"测试","image_url":"javascript:alert(1)"}).status_code==422


def test_origin_and_payload_guard(clients):
    admin,member=clients
    assert admin.get("/api/state",headers={"Origin":"https://evil.example"}).status_code==403
    assert admin.post("/api/sessions",json={"idempotency_key":"test-1234","minutes":10,"difficulty":5,"user_id":"someone"}).status_code==422
    assert TestClient(app).get("/api/not-an-api").status_code==404


def test_legacy_migration_once(tmp_path,monkeypatch):
    path=tmp_path/"old.db"
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE profile(id INTEGER PRIMARY KEY,body TEXT); CREATE TABLE plans(id TEXT PRIMARY KEY,body TEXT,base_version INTEGER,created_at TEXT); CREATE TABLE sessions(id TEXT PRIMARY KEY,idem TEXT UNIQUE,request TEXT,body TEXT,created_at TEXT); CREATE TABLE runs(id TEXT PRIMARY KEY,body TEXT,created_at TEXT);")
        import json
        from backend.app.models import Profile
        db.execute("INSERT INTO profile VALUES (1,?)",(json.dumps(Profile(sport="badminton",name="原球友").model_dump()),))
        record={"id":"old-session","sport":"badminton","minutes":15,"difficulty":5,"created_at":"2026-11-01T00:00:00Z","notes":"旧记录"}
        db.execute("INSERT INTO sessions VALUES (?,?,?,?,?)",("old-session","old-key-1234",json.dumps({"idempotency_key":"old-key-1234"}),json.dumps(record),record["created_at"]))
    monkeypatch.setenv("SPORT_AGENT_DB",str(path));_auth_attempts.clear()
    first,second=TestClient(app),TestClient(app)
    first.post("/api/auth/register",json={"username":"first","password":"test-password-123"})
    second.post("/api/auth/register",json={"username":"second","password":"test-password-123"})
    assert first.get("/api/state").json()["profile"]["name"]=="原球友"
    assert len(first.get("/api/state").json()["sessions"])==1
    assert second.get("/api/state").json()["sessions"]==[]
    assert first.get("/api/growth").json()["execution"]==[]


def test_negated_symptoms_and_completion_feedback():
    from backend.app.agent import classify
    from backend.app.demo import generate_demo
    from backend.app.models import Profile, Exercise
    from pydantic import ValidationError
    assert classify("没有受伤，帮我安排训练")=="plan_create"
    assert classify("没有受伤，但是膝盖疼，安排训练")=="safety"
    payload={"profile":Profile().model_dump(),"intent":"plan_create","sessions":[{"difficulty":3,"notes":"没有完成","completion_percent":50,"pain":"none"}],"evidence":[]}
    result=generate_demo(payload)
    assert sum(b["minutes"] for b in result["plan"]["blocks"])==24
    payload["sessions"][0]["pain"]="discomfort"
    assert generate_demo(payload)["plan"] is None
    with pytest.raises(ValidationError):
        Exercise(name="   ",sets=[])


def test_concurrent_schema_initialization(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    target=tmp_path/"concurrent.db"
    with ThreadPoolExecutor(max_workers=4) as workers:
        stores=list(workers.map(lambda _:Store(target),range(8)))
    assert all(s.profile()["sport"]=="fitness" for s in stores)


@pytest.mark.parametrize("message,expected", [
    ("热量缺口是什么意思，如何记录饮食和体重趋势", "sport_qa"),
    ("如何记录卧推工作组", "sport_qa"),
    ("记录里有哪些字段", "sport_qa"),
    ("怎么在系统里记录训练", "sport_qa"),
    ("根据我的训练记录安排下一次计划", "plan_create"),
    ("记录今天练了25分钟，顺便调整下次计划", "plan_adjust"),
    ("记录我今天训练了20分钟", "training_record"),
])
def test_logging_questions_are_not_submit_requests(message, expected):
    from backend.app.agent import classify
    assert classify(message) == expected


@pytest.mark.parametrize("message,expected", [
    ("我想学习卧推：讲清起始姿势、动作过程和两个常见错误，附资料引用，不需要训练计划。", "sport_qa"),
    ("动作怎么避免受伤", "sport_qa"),
    ("如何预防受伤", "sport_qa"),
    ("卧推如何避免肩部受伤", "sport_qa"),
    ("我现在肩膀疼，动作怎么避免受伤", "safety"),
    ("复盘最近的训练，不需要训练计划", "progress_review"),
    ("记录今天练了20分钟，不需要训练计划", "training_record"),
])
def test_learning_without_plan_and_general_prevention(message, expected):
    from backend.app.agent import classify
    assert classify(message) == expected
