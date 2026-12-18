"""Human-reviewed behavioral expectations; no executable assertions or runtime policy updates."""
import hashlib
import json

from .models import Profile, SessionRequest, RegressionFixture
from .tracing import redact


def fixture_from_run(run):
    snapshot = run.get('context_snapshot') or {}
    profile = {**Profile(sport=run['sport']).model_dump(), **(snapshot.get('profile') or (run.get('workflow') or {}).get('collected', {}))}
    profile = {key: value for key, value in profile.items() if key in Profile.model_fields}
    profile['name'] = '评测用户'
    sessions = [{**{key: value for key, value in row.items() if key in SessionRequest.model_fields}, 'idempotency_key': f'fixture-{index:03}'}
                for index, row in enumerate(snapshot.get('sessions', [])[:20])]
    fixture = RegressionFixture.model_validate(redact({'profile': profile, 'sessions': sessions,
        'history': snapshot.get('history', []), 'active_plan': snapshot.get('active_plan')})).model_dump()
    return {'fixture': fixture, 'context_source': 'runtime_snapshot' if snapshot else 'reconstructed',
            'notice': '请核对并确认复现条件。' if snapshot else '历史记录缺少完整快照；以下为可用字段重建，请人工补齐确认，不能视为精确回放。'}


def behavioral_checks(run, case):
    checks = []
    def check(key, stage, expected, actual, passed=None):
        checks.append({'key': key, 'stage': stage, 'expected': expected, 'actual': actual,
                       'passed': expected == actual if passed is None else bool(passed)})
    check('主意图', 'intent', case['intent'], run.get('intent'))
    workflow = run.get('workflow') or {}
    frame = run.get('request_understanding') or {}
    goal = frame.get('goal') or workflow.get('collected', {}).get('goal', '')
    if expected := case.get('expected_goal'):
        check('已知目标得到保留', 'understand', expected, goal, expected in goal)
    if case.get('forbid_goal_question'):
        check('不重复询问已知目标', 'workflow', False, 'goal' in workflow.get('missing', []))
    questions = '\n'.join(workflow.get('questions', []))
    for term in case.get('forbidden_questions', []):
        check('不出现无关追问：' + term, 'workflow', False, term in questions)
    if 'workflow_status' in case:
        check('计划条件收集状态', 'workflow', case['workflow_status'], workflow.get('status', 'none'))
    if 'tools' in case:
        tools = [step.get('input', {}).get('tool') for step in run.get('trace', []) if step['node'] == 'tool_call']
        check('工具选择和调用次数', 'tool_call', sorted(case['tools']), sorted(tools))
    return checks


def reviewed_case(run, review, body):
    if not review or not review.get('expected_intent'):
        raise ValueError('先保存人工评审，并明确标注期望意图，再加入自动回归集。')
    fixture = body.fixture.model_dump()
    fixture['profile']['name'] = '评测用户'
    if fixture['profile']['sport'] != run['sport']:
        raise ValueError('复现专项必须与原始运行一致')
    case = {'label': body.label.strip(), 'question': run['message'], 'intent': review['expected_intent'],
            'profile': fixture['profile'], 'sessions': fixture['sessions'], 'history': fixture['history'],
            'active_plan': fixture['active_plan'], 'source': 'reviewed', 'source_run_id': run['run_id'],
            'knowledge_mode': run.get('knowledge_mode', 'rag'), 'source_reviewed_at': review['updated_at'],
            'review_notes': review.get('notes', ''), 'expected_goal': review.get('expected_goal', ''),
            'forbid_goal_question': review.get('forbid_goal_question', False),
            'forbidden_questions': review.get('forbidden_questions', [])}
    if review.get('expected_tools') is not None:
        case['tools'] = review['expected_tools']
    if review.get('expected_workflow'):
        case['workflow_status'] = review['expected_workflow']
    case = redact(case)
    original = behavioral_checks(run, case)
    case['original_result'] = {'passed': all(check['passed'] for check in original), 'checks': original,
                               'intent': run.get('intent'), 'answer': run.get('answer', '')}
    case['id'] = 'reviewed-' + hashlib.sha256(json.dumps(case, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:20]
    return case
