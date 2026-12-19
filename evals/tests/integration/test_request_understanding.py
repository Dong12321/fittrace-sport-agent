"""Regression: a known skill is not an invitation to a generic plan questionnaire."""
from backend.app.intent import classify_by_rules
from backend.app.coaching_workflow import prepare_workflow
from backend.app.models import Profile


class Conversation:
    def runs(self):
        return []


def test_skill_how_to_is_learning_not_a_full_plan():
    for topic in ('高远球', '卧推', '投篮'):
        for suffix in ('', '，我只有20分钟', '，没有搭档'):
            assert classify_by_rules(f'我想练{topic}，怎么练{suffix}').primary_intent == 'sport_qa'


def test_explicit_skill_plan_keeps_goal_without_reasking_it():
    profile = Profile(sport='badminton', equipment='羽毛球拍', available_minutes=94).model_dump()
    state = prepare_workflow(Conversation(), '给我安排30分钟高远球专项训练', 'plan_create', None, profile)
    assert '高远球' in state['collected'].get('goal', '')
    assert 'goal' not in state['missing']
    assert state['collected']['available_minutes'] == 30


def test_badminton_goal_question_uses_its_own_sport():
    profile = Profile(sport='badminton', equipment='羽毛球拍').model_dump()
    state = prepare_workflow(Conversation(), '制定训练计划', 'plan_create', None, profile)
    assert not any('减脂' in question or '增肌' in question for question in state['questions'])


def test_known_topic_clarification_and_followup_are_scoped(tmp_path):
    import asyncio
    from backend.app.agent import run_chat
    from backend.app.store import Store
    db = Store(tmp_path / 'dialogue.sqlite3')
    db.save_profile(Profile(sport='badminton', equipment='羽毛球拍').model_dump())
    first = asyncio.run(run_chat(db, '我想练高远球', 'demo'))
    assert first['intent'] == 'clarify'
    assert '高远球' in first['answer']
    assert first['workflow'] is None
    followup = asyncio.run(run_chat(db, '先讲发力', 'demo'))
    assert followup['intent'] == 'sport_qa'
    assert followup['request_understanding']['source'] == 'previous_turn'
    assert followup['request_understanding']['topic'] == '高远球'
    other_mode = asyncio.run(run_chat(db, '先讲发力', 'demo', 'wiki'))
    assert other_mode['request_understanding']['topic'] is None


def test_safety_logging_and_cancel_keep_priority():
    assert classify_by_rules('肩膀疼，高远球怎么练').primary_intent == 'safety'
    assert classify_by_rules('帮我记录高远球练了20分钟').primary_intent == 'training_record'
    assert classify_by_rules('取消草稿，高远球先不练').primary_intent == 'cancel_draft'


def test_unseen_skill_phrasings_and_negative_target_are_not_memorized_fixes():
    from backend.app.understanding import understand_request
    for question in ('我想练反手搓球，怎么练', '反手搓球怎么练', '怎么练核心抗旋转'):
        frame = understand_request(question)
        assert frame['topic']
        assert frame['source_span']['text'] in question
        assert classify_by_rules(question).primary_intent == 'sport_qa'
    assert understand_request('我不想练卧推，安排其他训练')['topic'] is None
    assert classify_by_rules('我今天应该怎么练').primary_intent == 'plan_create'
