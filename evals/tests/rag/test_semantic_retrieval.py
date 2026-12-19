import asyncio
import json

from rag import retrieval


def test_semantic_only_recall_cache_and_invalidation(tmp_path, monkeypatch):
    corpus_path = tmp_path / "corpus.json"
    corpus_path.write_bytes(retrieval.DATA_PATH.read_bytes())
    monkeypatch.setattr(retrieval, "DATA_PATH", corpus_path)
    target = next(chunk for chunk in retrieval.knowledge_summary()["chunks"] if chunk["parent_id"] == "BA-002")
    target_text = f"{target['title']}\n{target['text']}"
    query = "zyxw-semantics-only"
    calls = []

    async def embed(texts, dimensions=2):
        calls.append(texts)
        values = [[0.5, 3 ** 0.5 / 2] if text == target_text else
                  [1, 0] if "\n" not in text else [0, 1] for text in texts]
        return {"model": "text-embedding-v4", "dimensions": dimensions,
                "vectors": [row + [0] * (dimensions - 2) for row in values]}

    def fetch(question=query, dimensions=2, embedder=embed):
        return asyncio.run(retrieval.retrieve_async(question, "badminton", embedder=embedder,
                                                    model="text-embedding-v4", dimensions=dimensions))

    assert retrieval.retrieve(query, "badminton")["evidence"] == []
    result = fetch()
    assert [chunk["id"] for chunk in result["evidence"]] == [target["id"]]
    diagnostics = result["trace"][0]["output"]
    assert diagnostics["dense_mode"] == "bailian_embedding"
    assert diagnostics["sparse"] == []
    assert diagnostics["dense"] == [{"id": target["id"], "score": 0.50}]
    assert len(calls) == 2
    path = tmp_path / "rag-embeddings-v1.json"
    original = json.loads(path.read_text(encoding="utf-8"))
    assert original["model"] == "text-embedding-v4" and original["dimensions"] == 2

    assert fetch()["evidence"] == result["evidence"]
    assert len(calls) == 2
    retrieval._index.cache_clear()
    fetch("another-paraphrase")
    assert calls[2:] == [["another-paraphrase"]]

    fetch(dimensions=3, embedder=lambda texts: embed(texts, 3))
    assert len(calls) == 5
    assert json.loads(path.read_text(encoding="utf-8"))["dimensions"] == 3

    document = retrieval.knowledge_document("BA-002")
    retrieval.save_document({**document, "body": document["body"] + "\n补充训练资料。"})
    fetch()
    assert len(calls) == 7
    assert json.loads(path.read_text(encoding="utf-8"))["corpus_hash"] != original["corpus_hash"]
    assert not list(tmp_path.glob("*.tmp"))


def test_semantic_failure_falls_back_to_local(tmp_path):
    async def unavailable(texts):
        raise asyncio.TimeoutError

    local = retrieval.retrieve("高远球", "badminton", verified_topic="高远球")
    result = asyncio.run(retrieval.retrieve_async("高远球", "badminton", verified_topic="高远球",
                                                 embedder=unavailable, model="text-embedding-v4", dimensions=2))
    assert result["evidence"] == local["evidence"]
    assert result["trace"][0]["output"]["dense_mode"] == "local_lsa_fallback"
    assert not (tmp_path / "rag-embeddings-v1.json").exists()
