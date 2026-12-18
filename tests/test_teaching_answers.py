import asyncio
import json
import sqlite3

import pytest

from backend.app import providers
from backend.app.agent import run_chat
from backend.app.models import Profile
from backend.app.store import Store
from rag import retrieval
from wiki import knowledge_document


@pytest.fixture
def learner(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_WIKI_DB", str(tmp_path / "wiki.sqlite3"))
    store = Store(tmp_path / "state.sqlite3")
    store.save_profile(Profile(sport="badminton", has_court=False, has_partner=False).model_dump())
    return store


@pytest.mark.parametrize("mode", ["rag", "wiki"])
def test_clear_teaching_uses_only_checked_sources_and_scoped_context(learner, monkeypatch, mode):
    async def unsafe_reply(payload):
        assert payload["answer_style"] == "teaching"
        assert not ({"sessions", "history", "active_plan"} & payload.keys())
        assert payload["profile"]["has_court"] is False
        assert {item["parent_id"] for item in payload["evidence"]} == {"BA-003"}
        return {"answer": "两人距离5米，打三组，每组10个。", "plan": None}

    monkeypatch.setattr(providers, "generate_bailian", unsafe_reply)
    run = asyncio.run(run_chat(learner, "我想练高远球，怎么练", "bailian", mode))
    assert run["intent"] == "sport_qa"
    assert not run["workflow"] and not run["draft_plan"] and not run["tool_results"]
    assert run["evidence"][0]["verified"]
    assert run["evidence"][0]["media"][0]["url"].endswith("PpEuZmHTVsM")
    assert any(step["node"] == "teaching_fallback" for step in run["trace"])
    assert "5米" not in run["answer"] and "三组" not in run["answer"]
    assert "高远球" in run["answer"]


@pytest.mark.parametrize("answer,accepted", [
    ("分 3 个要点：双脚外展约 30 度，下放停顿 1 秒，保持核心稳定。", True),
    ("分 2 个步骤，先向外移半步，双脚比肩宽 10 厘米。", True),
    ("保持核心稳定。" * 71 + "抬头。", True),
    ("保持核心稳定。" * 71 + "抬头。稳", False),
    ("建议卧推 60kg 做 4 组每组 10 次", False),
    ("做 4 组，休息 30 秒，再练习 5 分钟。", False),
])
def test_teaching_distinguishes_technique_from_prescriptions(learner, monkeypatch, answer, accepted):
    async def reply(payload):
        assert payload["answer_style"] == "teaching"
        return {"answer": answer, "plan": None}

    monkeypatch.setattr(providers, "generate_bailian", reply)
    run = asyncio.run(run_chat(learner, "高远球怎么练？", "bailian", live_external=False))
    assert (run["answer"] == answer) is accepted
    assert any(step["node"] == "teaching_fallback" for step in run["trace"]) is not accepted


@pytest.mark.parametrize("question", ["反手高远球怎么练？", "后场步法应该怎么学？"])
def test_uncovered_technique_cannot_use_nearby_unverified_evidence(learner, tmp_path, monkeypatch, question):
    original = json.loads(retrieval.DATA_PATH.read_text(encoding="utf-8"))
    corpus = [page for page in original if page["id"] in {"BA-002", "BA-003"}]
    unverified = next(page for page in corpus if page["id"] == "BA-002")
    unverified.update(verified=False, review_status="not_professionally_reviewed")
    unverified.pop("source_checked_at", None)
    path = tmp_path / "uncovered-corpus.json"
    path.write_text(json.dumps(corpus, ensure_ascii=False), encoding="utf-8")

    async def unexpected_model(_):
        pytest.fail("Without a checked source, don't generate unsupported coaching instructions.")

    monkeypatch.setattr(retrieval, "DATA_PATH", path)
    monkeypatch.setattr(providers, "generate_bailian", unexpected_model)
    retrieval._corpus.cache_clear()
    retrieval._index.cache_clear()
    try:
        run = asyncio.run(run_chat(learner, question, "bailian", live_external=False))
    finally:
        retrieval._corpus.cache_clear()
        retrieval._index.cache_clear()
    assert run["intent"] == "sport_qa"
    assert run["evidence"] == []
    assert "没有能核对到原文" in run["answer"]


def test_existing_wiki_gets_checked_revision_without_replacing_history(tmp_path, monkeypatch):
    path = tmp_path / "existing-wiki.sqlite3"
    monkeypatch.setenv("SPORT_AGENT_WIKI_DB", str(path))
    seed = knowledge_document("BA-003")
    old = {**seed, "title": "头顶击球的发力顺序：先到位，再连贯击球", "version": "2026-11-06.2",
           "body": "原始资料内容", "verified": False, "review_status": "not_professionally_reviewed"}
    with sqlite3.connect(path) as db:
        db.execute("UPDATE wiki_revisions SET document=? WHERE page_id='BA-003' AND revision=1",
                   (json.dumps(old, ensure_ascii=False),))

    assert knowledge_document("BA-003")["revision"] == 2
    assert knowledge_document("BA-003")["verified"] is True
    assert knowledge_document("BA-003", revision=1)["body"] == "原始资料内容"


@pytest.mark.parametrize("mode", ["rag", "wiki"])
def test_new_materials_reach_teaching_answers(learner, mode):
    cases = [
        ("fitness", "只有哑铃，哑铃卧推怎么做？", "FT-012"),
        ("badminton", "没有搭档，反手低发球怎么练？", "BA-007"),
        ("basketball", "右手上篮用哪只脚起跳？", "BB-004"),
    ]

    async def check():
        for sport, question, document_id in cases:
            learner.save_profile(Profile(sport=sport, has_partner=False).model_dump())
            run = await run_chat(learner, question, "demo", mode)
            assert run["intent"] == "sport_qa", question
            assert run["draft_plan"] is None
            assert {item["parent_id"] for item in run["evidence"]} == {document_id}
            assert all(item["verified"] and item["source_url"] for item in run["evidence"])

    asyncio.run(check())
