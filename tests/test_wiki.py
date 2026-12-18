import json

from fastapi.testclient import TestClient

from backend.app.main import app, _auth_attempts


def test_wiki_mode_preserves_citations_revisions_and_rag_source(tmp_path, monkeypatch):
    monkeypatch.setenv("SPORT_AGENT_DB", str(tmp_path / "accounts.sqlite3"))
    monkeypatch.setenv("SPORT_AGENT_WIKI_DB", str(tmp_path / "wiki.sqlite3"))
    _auth_attempts.clear()
    admin, member = TestClient(app), TestClient(app)
    for client, name in ((admin, "wiki-admin"), (member, "wiki-member")):
        assert client.post("/api/auth/register", json={"username": name, "password": "test-password-123"}).is_success
    url = "/api/knowledge/FT-002?mode=wiki"
    original = member.get(url).json()
    assert original["revision"] == 1 and original["related_pages"]
    payload = {**original, "body": original["body"] + "\n\n复查后补充的版本说明。", "verified": False}
    path = "/api/admin/knowledge/FT-002?mode=wiki"
    assert member.put(path, json=payload).status_code == 403
    assert admin.put(path, json=payload).json()["revision"] == 2
    assert admin.put(path, json=payload).status_code == 422
    assert member.get(url + "&revision=1").json()["body"] == original["body"]
    edited = member.get(url).json()
    assert edited["revision"] == 2 and edited["verified"] is False
    assert member.get("/api/knowledge/FT-002").json()["body"] == original["body"]
    answer = member.post("/api/chat", json={"message": "杠铃卧推时肩胛骨应该怎么放？", "provider": "demo", "knowledge_mode": "wiki"})
    assert answer.is_success
    evidence = answer.json()["evidence"]
    assert all(item["parent_id"] != "FT-002" and item["review_status"] == "source_checked" for item in evidence)
    if not evidence:
        assert "没有能核对到原文" in answer.json()["answer"]
    run = next(run for run in admin.get("/api/admin/runs").json() if run["run_id"] == answer.json()["run_id"])
    assert any(step["node"] == "wiki_lookup" for step in run["trace"])


def test_wiki_edits_keep_verified_source_and_allow_explicit_downgrade(tmp_path, monkeypatch):
    from wiki import knowledge_document, retrieve, save_document

    monkeypatch.setenv("SPORT_AGENT_WIKI_DB", str(tmp_path / "wiki.sqlite3"))
    checked = knowledge_document("BA-003")
    metadata = ("verified", "review_status", "source_checked_at", "kind")
    edit = {key: value for key, value in checked.items() if key not in metadata}
    edit["body"] += "\n核对标点。"
    saved = save_document(edit)
    assert {key: saved[key] for key in metadata} == {key: checked[key] for key in metadata}
    assert retrieve("高远球", "badminton", verified_topic="高远球")["evidence"][0]["revision"] == saved["revision"]
    downgraded = save_document({**saved, "verified": False})
    assert downgraded["review_status"] == "not_professionally_reviewed"
    assert "source_checked_at" not in downgraded
    assert retrieve("高远球", "badminton", verified_topic="高远球")["evidence"] == []
    assert knowledge_document("BA-003", saved["revision"])["verified"] is True


def test_wiki_expands_one_hop_and_respects_sport_and_review(tmp_path, monkeypatch):
    import wiki

    pages = [{"id": page_id, "title": title, "sport": sport, "category": [sport], "body": "body",
              "source": "test", "source_url": "https://example.com", "verified": verified,
              "review_status": "source_checked" if verified else "not_professionally_reviewed"}
             for page_id, title, sport, verified in [
                 ("A", "needle pressure", "fitness", True), ("B", "support", "fitness", False),
                 ("C", "second hop", "fitness", False), ("D", "pressure", "fitness", True),
                 ("E", "pressure", "fitness", True), ("F", "other sport", "badminton", True),
             ]]
    seed = tmp_path / "wiki-seed.json"
    seed.write_text(json.dumps(pages), encoding="utf-8")
    monkeypatch.setattr(wiki, "SEED", seed)
    monkeypatch.setattr(wiki, "LINKS", {"A": ["missing", "F", "B", "B"], "B": ["C"]})

    result = wiki.retrieve("needle", "fitness")
    assert [page["id"] for page in result["evidence"]] == ["A", "B"]
    assert result["evidence"][1]["via_link_from"] == "A"
    assert result["trace"][0]["output"] == {"direct_count": 1, "linked_count": 1}
    assert [page["id"] for page in wiki.retrieve("needle", "fitness", verified_topic="needle")["evidence"]] == ["A"]
    assert [page["id"] for page in wiki.retrieve("pressure", "fitness")["evidence"]] == ["A", "D", "B"]
    assert [page["id"] for page in wiki.retrieve("pressure", "fitness", top_k=1)["evidence"]] == ["A"]
    assert wiki.retrieve("unrelated", "fitness")["evidence"] == []
