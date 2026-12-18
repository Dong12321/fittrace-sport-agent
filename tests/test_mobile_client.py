"""Web cookies and miniapp tokens share data without sharing admin access."""
import hashlib
import io
import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from backend.app.main import app, _auth_attempts
from backend.app.store import Store


@pytest.fixture
def clients(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORT_AGENT_DB', str(tmp_path / 'mobile.sqlite3'))
    _auth_attempts.clear()
    web, other = TestClient(app), TestClient(app)
    web.post('/api/auth/register', json={'username': 'mobile-owner', 'password': 'test-password-123'})
    other.post('/api/auth/register', json={'username': 'mobile-other', 'password': 'test-password-123'})
    return web, other


def paired(web):
    code = web.post('/api/auth/mobile/pairing').json()['code']
    mobile = TestClient(app)
    result = mobile.post('/api/auth/mobile/exchange', json={'code': code.lower()})
    assert result.status_code == 200, result.text
    token = result.json()['token']
    mobile.headers['Authorization'] = 'Bearer ' + token
    return mobile, token


def test_password_login_shares_web_identity_and_records(clients):
    web, other = clients
    mobile = TestClient(app)
    credentials = {'username': 'mobile-owner', 'password': 'test-password-123'}
    response = mobile.post('/api/auth/mobile/login', json=credentials)
    assert response.status_code == 200, response.text
    result = response.json()
    assert result['user'] == web.get('/api/auth/me').json()['user']
    assert response.headers['cache-control'] == 'no-store'
    assert 'set-cookie' not in response.headers
    assert result['expires_in'] == 86400
    mobile.headers['Authorization'] = 'Bearer ' + result['token']
    profile = web.get('/api/state').json()['profile']
    mobile.put('/api/profile', json={**profile, 'goal': '手机登录后的共同目标'})
    assert web.get('/api/state').json()['profile']['goal'] == '手机登录后的共同目标'
    assert other.get('/api/state').json()['profile']['goal'] != '手机登录后的共同目标'
    body = {'idempotency_key': 'password-login-test', 'sport': 'fitness', 'minutes': 20, 'difficulty': 5}
    assert mobile.post('/api/sessions', json=body).status_code == 200
    assert len(web.get('/api/state').json()['sessions']) == 1
    assert mobile.get('/api/admin/users').status_code == 403
    assert mobile.post('/api/auth/logout').status_code == 200
    assert mobile.get('/api/state').status_code == 401
    assert web.get('/api/state').status_code == 200


def test_wrong_password_and_rate_limit_create_no_session(clients):
    web, _ = clients
    mobile = TestClient(app)
    credentials = {'username': 'mobile-owner', 'password': 'wrong-password-123'}
    before = web.get('/api/auth/me').json()['user']['id']
    for username in ['mobile-owner', 'missing-user']:
        result = mobile.post('/api/auth/mobile/login', json={**credentials, 'username': username})
        assert result.status_code == 401
        assert result.json()['detail'] == '用户名或密码不正确'
        assert 'token' not in result.json()
    with Store().connection() as db:
        assert db.execute('SELECT COUNT(*) FROM mobile_sessions').fetchone()[0] == 0
    result = mobile.post('/api/auth/mobile/login', json={**credentials, 'user_id': before, 'role': 'admin'})
    assert result.status_code == 422
    statuses = [mobile.post('/api/auth/mobile/login', json=credentials).status_code for _ in range(31)]
    assert 429 in statuses


def test_pairing_once_expiry_regeneration_and_storage(clients):
    web, _ = clients
    first = web.post('/api/auth/mobile/pairing').json()['code']
    second = web.post('/api/auth/mobile/pairing')
    assert second.headers['cache-control'] == 'no-store'
    anon = TestClient(app)
    assert anon.post('/api/auth/mobile/exchange', json={'code': first}).status_code == 401
    code = second.json()['code']
    result = anon.post('/api/auth/mobile/exchange', json={'code': code})
    assert result.status_code == 200
    assert result.headers['cache-control'] == 'no-store'
    assert anon.post('/api/auth/mobile/exchange', json={'code': code}).status_code == 401
    assert anon.post('/api/auth/mobile/pairing').status_code == 401
    assert anon.post('/api/auth/mobile/exchange', json={'code': code, 'user_id': 'other'}).status_code == 422
    token = result.json()['token']
    with Store().connection() as db:
        rows = [tuple(r) for r in db.execute('SELECT * FROM mobile_sessions')]
        assert token not in str(rows)
        assert rows[0][0] == hashlib.sha256(token.encode()).hexdigest()
        db.execute('UPDATE mobile_sessions SET expires=0')
    assert anon.get('/api/state', headers={'Authorization': 'Bearer ' + token}).status_code == 401
    expired = web.post('/api/auth/mobile/pairing').json()['code']
    with Store().connection() as db:
        assert expired not in str([tuple(r) for r in db.execute('SELECT * FROM mobile_pairings')])
        db.execute('UPDATE mobile_pairings SET expires=0')
    assert anon.post('/api/auth/mobile/exchange', json={'code': expired}).status_code == 401


def test_two_devices_cannot_consume_same_code(clients):
    web, _ = clients
    code = web.post('/api/auth/mobile/pairing').json()['code']
    # Exercise the atomic storage boundary concurrently, without sharing an HTTP client.
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: Store().exchange_mobile_pairing(code), range(2)))
    assert sum(result is not None for result in results) == 1


def test_profiles_records_and_growth_shared_both_directions(clients):
    web, other = clients
    mobile, _ = paired(web)
    assert mobile.get('/api/state').json()['user']['id'] == web.get('/api/state').json()['user']['id']
    profile = web.get('/api/state').json()['profile']
    assert web.put('/api/profile', json={**profile, 'weight_kg': 70}).status_code == 200
    assert mobile.get('/api/state').json()['profile']['weight_kg'] == 70
    assert mobile.put('/api/profile', json={**profile, 'goal': '移动端修改目标'}).status_code == 200
    assert web.get('/api/state').json()['profile']['goal'] == '移动端修改目标'
    body = {'idempotency_key': 'mini-shared-record', 'sport': 'fitness', 'minutes': 35, 'difficulty': 6,
            'completion_percent': 80, 'pain': 'none', 'exercises': [{'name': '卧推', 'sets': [
                {'weight_kg': 50, 'reps': 8, 'warmup': False}, {'weight_kg': 50, 'reps': 8, 'warmup': False}]}]}
    first = mobile.post('/api/sessions', json=body)
    assert first.status_code == 200, first.text
    assert mobile.post('/api/sessions', json=body).json()['id'] == first.json()['id']
    assert len(web.get('/api/state').json()['sessions']) == 1
    assert web.post('/api/sessions', json={**body, 'idempotency_key': 'web-shared-record'}).status_code == 200
    assert len(mobile.get('/api/state').json()['sessions']) == 2
    assert mobile.get('/api/growth').json() == web.get('/api/growth').json()
    assert other.get('/api/state').json()['sessions'] == []
    assert mobile.put('/api/profile/sport', json={'sport': 'badminton'}).status_code == 200
    assert web.get('/api/state').json()['profile']['sport'] == 'badminton'


def test_mobile_admin_cannot_escalate_or_fallback_to_cookies(clients):
    web, _ = clients
    mobile, token = paired(web)
    assert web.get('/api/admin/users').status_code == 200
    for path in ['/api/admin/users', '/api/admin/runs', '/api/admin/evaluations']:
        assert mobile.get(path).status_code == 403
    assert mobile.post('/api/auth/mobile/pairing').status_code == 403
    assert mobile.post('/api/auth/mobile/revoke').status_code == 403
    cookie = web.cookies.get('courtwise_session')
    assert web.get('/api/state', headers={'Authorization': 'Bearer wrong'}).status_code == 401
    assert web.get('/api/state', headers={'Authorization': 'Bearer ' + cookie}).status_code == 401
    anon = TestClient(app)
    anon.cookies.set('courtwise_session', token)
    assert anon.get('/api/state').status_code == 401
    assert mobile.get('/api/state', headers={'Origin': 'https://unrelated.example'}).status_code == 403


def test_logout_revoke_and_account_isolation(clients):
    web, other = clients
    first, token = paired(web)
    second, _ = paired(web)
    foreign, _ = paired(other)
    assert first.post('/api/auth/logout').status_code == 200
    assert first.get('/api/state').status_code == 401
    assert web.get('/api/state').status_code == 200
    assert second.get('/api/state').status_code == 200
    pending = web.post('/api/auth/mobile/pairing').json()['code']
    assert web.post('/api/auth/mobile/revoke').status_code == 200
    assert second.get('/api/state').status_code == 401
    assert foreign.get('/api/state').status_code == 200
    assert TestClient(app).post('/api/auth/mobile/exchange', json={'code': pending}).status_code == 401


def test_private_photos_work_across_clients_but_not_accounts(clients):
    web, other = clients
    mobile, _ = paired(web)
    foreign, _ = paired(other)
    photo = io.BytesIO()
    Image.new('RGB', (40, 30), '#245442').save(photo, format='PNG')
    response = mobile.post('/api/equipment/upload', data={'data': json.dumps(
        {'sport': 'fitness', 'kind': 'achievement', 'name': '卧推60kg', 'weight_kg': 60, 'reps': 1})},
        files={'file': ('bench.png', photo.getvalue(), 'image/png')})
    assert response.status_code == 200, response.text
    item = response.json()
    assert web.get('/api/equipment').json()[0]['id'] == item['id']
    assert mobile.get(item['image_url']).status_code == web.get(item['image_url']).status_code == 200
    assert foreign.get(item['image_url']).status_code == 404
    assert TestClient(app).get(item['image_url']).status_code == 401
    assert mobile.delete('/api/equipment/' + item['id']).status_code == 200
    assert web.get(item['image_url']).status_code == 404


def test_chat_record_write_requires_confirmation_and_is_shared(clients):
    web, other = clients
    mobile, _ = paired(web)
    run = mobile.post('/api/chat', json={'message': '帮我记录今天训练了20分钟', 'provider': 'demo'}).json()
    assert run['status'] == 'waiting_tool'
    assert web.get('/api/state').json()['sessions'] == []
    path = '/api/chat/' + run['run_id'] + '/tool/confirm'
    values = {'minutes': 20, 'difficulty': 5, 'notes': '手机确认'}
    assert other.post(path, json=values).status_code == 404
    assert mobile.post(path, json=values).status_code == 200
    assert mobile.post(path, json=values).status_code == 200
    assert len(web.get('/api/state').json()['sessions']) == 1
    assert web.get('/api/runs/' + run['run_id']).json()['tool_action']['status'] == 'executed'


def test_followup_context_never_crosses_user_sport_or_knowledge_mode(clients):
    from backend.app.agent import conversation_runs
    web, other = clients
    owner = web.get('/api/state').json()['user']['id']
    other_id = other.get('/api/state').json()['user']['id']
    db = Store(user_id=owner)
    db.save_run({'run_id': 'fitness-rag', 'sport': 'fitness', 'knowledge_mode': 'rag', 'message': '卧推', 'answer': '动作解释'})
    db.save_run({'run_id': 'fitness-wiki', 'sport': 'fitness', 'knowledge_mode': 'wiki', 'message': '热量', 'answer': '饮食解释'})
    db.save_run({'run_id': 'badminton-rag', 'sport': 'badminton', 'knowledge_mode': 'rag', 'message': '步法', 'answer': '移动解释'})
    assert [r['run_id'] for r in conversation_runs(db, 'fitness', 'rag')] == ['fitness-rag']
    assert [r['run_id'] for r in conversation_runs(db, 'fitness', 'wiki')] == ['fitness-wiki']
    assert conversation_runs(Store(user_id=other_id), 'fitness', 'rag') == []


@pytest.mark.parametrize('mode', ['rag', 'wiki'])
def test_shared_agent_plan_and_sources_real_mcp_demo_model(clients, mode):
    web, other = clients
    mobile, _ = paired(web)
    mobile.put('/api/profile/sport', json={'sport': 'badminton'})
    profile = mobile.get('/api/state').json()['profile']
    mobile.put('/api/profile', json={**profile, 'goal': '提高步法', 'equipment': '球拍', 'injury_status': '无伤痛'})
    response = mobile.post('/api/chat', json={'message': '安排20分钟训练', 'provider': 'demo', 'knowledge_mode': mode})
    assert response.status_code == 200, response.text
    run = response.json()
    assert run['draft_plan'] and 'trace' not in run
    assert web.get('/api/runs/' + run['run_id']).json() == run
    assert other.get('/api/runs/' + run['run_id']).status_code == 404
    plan = run['draft_plan']
    assert mobile.post('/api/plans/' + plan['id'] + '/confirm', json={'expected_version': plan['base_version']}).status_code == 200
    assert web.get('/api/state').json()['active_plan']['id'] == plan['id']
    assert web.get('/api/admin/runs').json()[0]['trace']
    if run['evidence']:
        evidence = run['evidence'][0]
        assert mobile.get('/api/knowledge/' + evidence['parent_id'], params={'mode': mode}).status_code == 200
