import json

import pytest

from rag import knowledge_document, knowledge_summary, retrieve, save_document
from rag import retrieval


def test_three_sport_isolation_and_complete_learning_materials():
    summary = knowledge_summary()
    documents = summary["documents"]
    assert {d["sport"] for d in documents} == {"fitness", "badminton", "basketball"}
    for doc in documents:
        full = knowledge_document(doc["id"])
        chunks = [chunk for chunk in summary["chunks"] if chunk["parent_id"] == doc["id"]]
        assert len(chunks) == doc["chunk_count"] >= 3
        assert all(chunk["text"] and chunk["text"] in full["body"] for chunk in chunks)
        assert len(full["category"]) >= 2
        assert full["source_url"].startswith("https://")
        if full["verified"]:
            assert full["review_status"] == "source_checked"
            assert full["source_checked_at"]
        assert all(item["url"].startswith(("https://", "http://")) for item in full["media"])
    evidence = retrieve("坐姿推胸机应该怎么调座椅", "fitness")["evidence"]
    assert evidence and all(e["parent_id"].startswith("FT-") for e in evidence)
    assert any(e["parent_id"] == "FT-003" for e in evidence)
    assert all(e["category"] and e["source_url"] and "media" in e for e in evidence)


def test_editor_is_atomic_validates_links_and_invalidates_cached_indexes(tmp_path, monkeypatch):
    original = json.loads(retrieval.DATA_PATH.read_text(encoding="utf-8"))
    unverified = next(doc for doc in original if doc["id"] == "FT-002")
    unverified.update(verified=False, review_status="not_professionally_reviewed")
    unverified.pop("source_checked_at", None)
    copied = tmp_path / "corpus.json"
    copied.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    try:
        with monkeypatch.context() as patch:
            patch.setattr(retrieval, "DATA_PATH", copied)
            retrieval._corpus.cache_clear()
            retrieval._index.cache_clear()
            retrieve("卧推", "fitness")
            doc = knowledge_document("FT-002")
            doc["body"] = "## 火星测试唯一短语\n火星测试唯一短语用于验证编辑后检索更新。"
            doc["title"] = "火星测试唯一短语"
            doc["verified"] = True
            saved = save_document(doc)
            assert saved["verified"] is False
            assert any("火星测试" in e["text"] for e in retrieve("火星测试唯一短语", "fitness")["evidence"])
            assert knowledge_document("FT-002::01")["body"] == doc["body"]
            before = copied.read_bytes()
            with pytest.raises(ValueError):
                save_document({**doc, "source_url": "javascript:alert(1)"})
            assert copied.read_bytes() == before
            with pytest.raises(ValueError):
                save_document({**doc, "media": [{"type": "image", "title": "bad", "url": "data:text/html,hello"}]})
            assert copied.read_bytes() == before
            created = save_document({**doc, "id": "FT-NEW"})
            assert created["id"] == "FT-NEW"
            assert len(json.loads(copied.read_text(encoding="utf-8"))) == len(original) + 1
    finally:
        retrieval._corpus.cache_clear()
        retrieval._index.cache_clear()


def test_learning_detail_does_not_mutate_cached_content():
    doc = knowledge_document("BA-003")
    doc["media"].clear()
    doc["category"].append("bad")
    uncached = knowledge_document("BA-003")
    assert uncached["media"]
    assert "bad" not in uncached["category"]
    assert knowledge_document("not-existing") is None


def test_save_preserves_verified_teaching_source_until_explicit_downgrade(tmp_path, monkeypatch):
    copied = tmp_path / "corpus.json"
    docs = json.loads(retrieval.DATA_PATH.read_text(encoding="utf-8"))
    checked = next(doc for doc in docs if doc["id"] == "BA-003")
    checked["kind"] = "teaching_card"
    copied.write_text(json.dumps(docs, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(retrieval, "DATA_PATH", copied)
    retrieval._corpus.cache_clear()
    retrieval._index.cache_clear()
    try:
        metadata = ("verified", "review_status", "source_checked_at", "kind")
        edit = {key: value for key, value in checked.items() if key not in metadata}
        edit["body"] += "\n核对标点。"
        saved = save_document(edit)
        assert {key: saved[key] for key in metadata} == {key: checked[key] for key in metadata}
        assert retrieve("高远球", "badminton", verified_topic="高远球")["evidence"]

        created = save_document({**checked, "id": "BA-NEW"})
        assert created["verified"] is False and created["review_status"] == "not_professionally_reviewed"
        assert "source_checked_at" not in created

        downgraded = save_document({**edit, "review_status": "not_professionally_reviewed"})
        assert downgraded["verified"] is False and downgraded["kind"] == "teaching_card"
        assert "source_checked_at" not in downgraded
        assert retrieve("高远球", "badminton", verified_topic="高远球")["evidence"] == []
    finally:
        retrieval._corpus.cache_clear()
        retrieval._index.cache_clear()
