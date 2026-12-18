import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from backend.app import evaluation
from backend.app.main import app, _auth_attempts
from backend.app.models import Profile
from backend.app.store import Store


@pytest.fixture
def scenario(tmp_path, monkeypatch):
    monkeypatch.setenv('SPORT_AGENT_DB', str(tmp_path / 'review-source.sqlite3'))
    _auth_attempts.clear()
    admin, member = TestClient(app), TestClient(app)
    user = admin.post('/api/auth/register', json={'username': 'review-admin', 'password': 'only-test-password'}).json()['user']
    member.post('/api/auth/register', json={'username': 'review-member', 'password': 'only-test-password'})
    db = Store(user_id=user['id'])
    profile = Profile(sport='badminton', equipment='羽毛球拍', available_minutes=94).model_dump()
    db.save_profile(profile)
    run = db.save_run({'run_id': 'real-badminton-failure', 'sport': 'badminton', 'knowledge_mode': 'rag',
        'message': '我想练高远球，怎么练', 'answer': '这份计划主要想达到什么目标？例如减脂、增肌。',
        'intent': 'plan_create', 'status': 'waiting_information', 'draft_plan': None,
        'workflow': {'collected': {'equipment': '羽毛球拍', 'available_minutes': 94}, 'missing': ['goal', 'injury_status'],
            'questions': ['目标是什么？例如减脂、增肌。'], 'status': 'waiting_information'},
        'trace': [{'node': 'intent', 'status': 'ok'}]})
    review = {'overall_verdict': 'fail', 'expected_intent': 'sport_qa', 'answer_score': 1,
        'expected_goal': '高远球', 'forbid_goal_question': True, 'forbidden_questions': ['减脂', '增肌'],
        'expected_workflow': 'none', 'expected_tools': [], 'stage_labels': {'intent': 'fail', 'workflow': 'fail'},
        'notes': '用户已说明高远球，技术问答不应进入通用计划问卷。'}
    return admin, member, db, run, review


def promote(admin, run, review):
    assert admin.put('/api/admin/evaluations/' + run['run_id'], json=review).status_code == 200
    draft = admin.get('/api/admin/regression-fixture/' + run['run_id']).json()
    body = {'label': '高远球技术学习不应重复追问目标', 'fixture': draft['fixture'], 'context_confirmed': True}
    response = admin.post('/api/admin/regression-cases/' + run['run_id'], json=body)
    assert response.status_code == 201, response.text
    return response.json(), body


def test_real_failure_review_becomes_frozen_case_and_replays_successfully(scenario):
    admin, member, db, run, review = scenario
    # The old request has no full snapshot; never substitute the owner's current profile.
    db.save_profile({**db.profile(), 'available_minutes': 5})
    draft = admin.get('/api/admin/regression-fixture/' + run['run_id']).json()
    assert draft['context_source'] == 'reconstructed'
    assert draft['fixture']['profile']['available_minutes'] == 94
    case, body = promote(admin, run, review)
    assert not case['original_result']['passed']
    assert sum(not check['passed'] for check in case['original_result']['checks']) >= 4
    assert admin.post('/api/admin/regression-cases/' + run['run_id'], json=body).json()['id'] == case['id']
    assert len(admin.get('/api/admin/regression-cases').json()) == 1
    result = admin.post('/api/admin/evaluation-batches', json={'suite': 'reviewed', 'provider': 'demo', 'knowledge_mode': 'rag'})
    assert result.status_code == 201, result.text
    batch = result.json()
    assert batch['case_count'] == batch['passed_count'] == 1, batch['cases'][0]['checks']
    assert batch['source_counts']['baseline']['total'] == 0
    assert batch['source_counts']['reviewed'] == {'total': 1, 'passed': 1}
    rerun = batch['cases'][0]
    assert rerun['run']['request_understanding']['topic'] == '高远球'
    assert rerun['run']['workflow'] is None
    assert not rerun['original_result']['passed']
    assert db.run(run['run_id'])['intent'] == 'plan_create'
    assert db.profile()['available_minutes'] == 5
    assert db.sessions() == []
    assert len(db.runs()) == 1
    assert member.get('/api/admin/regression-cases').status_code == 403


def test_unreviewed_or_unconfirmed_problem_cannot_be_published(scenario):
    admin, member, _, run, review = scenario
    fixture = admin.get('/api/admin/regression-fixture/' + run['run_id']).json()['fixture']
    body = {'label': '未审核问题', 'fixture': fixture, 'context_confirmed': True}
    assert admin.post('/api/admin/regression-cases/' + run['run_id'], json=body).status_code == 409
    admin.put('/api/admin/evaluations/' + run['run_id'], json={**review, 'expected_intent': None})
    assert admin.post('/api/admin/regression-cases/' + run['run_id'], json=body).status_code == 409
    admin.put('/api/admin/evaluations/' + run['run_id'], json=review)
    assert admin.post('/api/admin/regression-cases/' + run['run_id'], json={**body, 'context_confirmed': False}).status_code == 422
    assert member.post('/api/admin/regression-cases/' + run['run_id'], json=body).status_code == 403
    fixture['profile']['sport'] = 'fitness'
    assert admin.post('/api/admin/regression-cases/' + run['run_id'], json=body).status_code == 409


def test_empty_review_suite_is_not_a_100_percent_pass(scenario):
    admin, _, _, _, _ = scenario
    response = admin.post('/api/admin/evaluation-batches', json={'suite': 'reviewed'})
    assert response.status_code == 409
    assert '没有用例' in response.json()['detail']
    catalog = admin.get('/api/admin/evaluation-cases').json()
    assert len([row for row in catalog['cases'] if row['source'] == 'baseline']) == 10


def test_corrected_gold_creates_new_version_without_changing_history(scenario):
    admin, _, _, run, review = scenario
    first, _ = promote(admin, run, review)
    second, _ = promote(admin, run, {**review, 'expected_goal': '练习高远球', 'notes': '细化期望，保留旧版本'})
    assert second['id'] != first['id']
    assert [row['id'] for row in admin.get('/api/admin/regression-cases').json()] == [second['id']]
    assert admin.delete('/api/admin/regression-cases/' + second['id']).status_code == 200
    assert admin.get('/api/admin/regression-cases').json() == []


def test_runner_reports_an_unexpected_tool_failure_instead_of_dropping_case(tmp_path, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError('do not expose secret failure content')
    monkeypatch.setattr(evaluation, 'run_chat', broken)
    case = {'id': 'tool-down', 'label': '工具异常', 'question': '高远球怎么练', 'intent': 'sport_qa', 'tools': []}
    result = asyncio.run(evaluation.evaluate_case(case, tmp_path / 'fault.sqlite3', evaluation.BatchRequest()))
    assert not result['passed']
    assert result['run']['status'] == 'failed'
    assert 'secret failure content' not in json.dumps(result)


@pytest.mark.parametrize('count,passed,exit_code', [(0, 0, 1), (1, 0, 1), (1, 1, 0)])
def test_release_entry_fails_for_empty_or_failed_suite(tmp_path, monkeypatch, count, passed, exit_code):
    import sys
    from backend.app import eval_cli
    output = tmp_path / 'regression.json'
    monkeypatch.setattr(sys, 'argv', ['eval_cli', '--output', str(output)])
    monkeypatch.setattr(eval_cli, 'dataset', lambda suite: {'cases': [{}] * count})
    async def result(settings):
        return {'case_count': count, 'passed_count': passed}
    monkeypatch.setattr(eval_cli, 'run_batch', result)
    assert eval_cli.main() == exit_code
    assert json.loads(output.read_text(encoding='utf-8'))['case_count'] == count
