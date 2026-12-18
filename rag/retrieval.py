from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import math
import re
import os
import tempfile
from threading import RLock
from urllib.parse import urlsplit
from collections import Counter
from functools import lru_cache
from pathlib import Path
from time import perf_counter

import numpy as np
from sklearn.decomposition import TruncatedSVD
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

MODE = "local-baseline: BM25 + LSA + RRF + lexical-rerank"
SEMANTIC_MODE = "BM25 + Bailian text-embedding-v4 + RRF + lexical-rerank"
ROOT = Path(__file__).resolve().parents[1]
DATA_PATH = ROOT / "data" / "exploration_cards.json"
SPORTS = {"fitness", "badminton", "basketball"}
_write_lock = RLock()
_corpus_version = None
_embedding_lock = None
_embedding_loop = None


def _terms(text: str) -> list[str]:
    """Chinese character bigrams avoid needing an extra segmentation package."""
    words = re.findall(r"[a-z0-9]+|[\u4e00-\u9fff]+", text.lower())
    return [term for word in words for term in (
        [word] if word.isascii() or len(word) == 1 else
        [word[i:i + 2] for i in range(len(word) - 1)]
    )]


def chunk_document(document: dict, max_chars: int = 600) -> list[dict]:
    """Keep complete drill cards intact; split prose by headings then sentences."""
    if max_chars < 80:
        raise ValueError("max_chars must be at least 80")
    if document["sport"] not in SPORTS:
        raise ValueError("Unsupported sport")
    body = document["body"].strip()
    if document.get("kind") == "drill":
        sections = [(document["title"], body)]
    else:
        pieces = re.split(r"(?m)^##\s+(.+?)\s*$", body)
        sections = [(document["title"], pieces[0].strip())] if pieces[0].strip() else []
        sections.extend((title.strip(), text.strip()) for title, text in zip(pieces[1::2], pieces[2::2]))

    parts = []
    for title, text in sections:
        if not text:
            continue
        if document.get("kind") == "drill" or len(text) <= max_chars:
            parts.append((title, text))
            continue
        current = ""
        for sentence in re.split(r"(?<=[。！？；])", text):
            if current and len(current) + len(sentence) > max_chars:
                parts.append((title, current))
                current = ""
            current += sentence
        if current:
            parts.append((title, current))

    return [{
        "id": f"{document['id']}::{i:02d}",
        "parent_id": document["id"],
        "parent_title": document["title"],
        "title": document["title"] if title == document["title"] else f"{document['title']} / {title}",
        "text": text,
        "sport": document["sport"],
        "source": document["source"],
        "verified": bool(document.get("verified", False)),
        "review_status": document.get("review_status"),
        "version": document["version"],
        "category": document.get("category", []),
        "source_url": document.get("source_url", ""),
        "media": document.get("media", []),
    } for i, (title, text) in enumerate(parts, start=1)]


@lru_cache(maxsize=1)
def _corpus() -> tuple[list[dict], list[dict]]:
    documents = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    ids = [d["id"] for d in documents]
    if len(ids) != len(set(ids)):
        raise ValueError("Duplicate document identifiers")
    return documents, [chunk for doc in documents for chunk in chunk_document(doc)]


def _refresh_corpus():
    global _corpus_version
    stat = DATA_PATH.stat()
    version = (DATA_PATH, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)
    if version != _corpus_version:
        _corpus.cache_clear()
        _index.cache_clear()
        _corpus_version = version


class _SportIndex:
    def __init__(self, sport: str):
        documents, self.corpus_chunks = _corpus()
        self.corpus_hash = hashlib.sha256(json.dumps(documents, sort_keys=True).encode("utf-8")).hexdigest()
        self.positions = [i for i, c in enumerate(self.corpus_chunks) if c["sport"] == sport]
        self.chunks = [self.corpus_chunks[i] for i in self.positions]
        self.query_vectors = {}
        if not self.chunks:
            return
        texts = [f"{c['title']}\n{c['text']}" for c in self.chunks]
        self.term_counts = [Counter(_terms(t)) for t in texts]
        self.lengths = np.array([sum(c.values()) for c in self.term_counts])
        self.average_length = float(self.lengths.mean())
        frequencies = Counter(term for counts in self.term_counts for term in counts)
        count = len(texts)
        self.idf = {term: math.log(1 + (count - frequency + 0.5) / (frequency + 0.5))
                    for term, frequency in frequencies.items()}
        self.vectorizer = TfidfVectorizer(analyzer="char", ngram_range=(2, 4), sublinear_tf=True)
        matrix = self.vectorizer.fit_transform(texts)
        self.svd = TruncatedSVD(n_components=max(1, min(64, count - 1, matrix.shape[1] - 1)), random_state=7)
        self.dense_vectors = normalize(self.svd.fit_transform(matrix))

    def scores(self, query: str, dense: np.ndarray | None = None) -> tuple[np.ndarray, np.ndarray]:
        if not self.chunks:
            return np.zeros(0), np.zeros(0)
        terms = set(_terms(query))
        sparse = np.zeros(len(self.chunks))
        for i, counts in enumerate(self.term_counts):
            for term in terms:
                tf = counts.get(term, 0)
                if tf:
                    sparse[i] += self.idf.get(term, 0) * tf * 2.5 / (
                        tf + 1.5 * (0.25 + 0.75 * self.lengths[i] / self.average_length)
                    )
        if dense is None:
            vector = self.vectorizer.transform([query])
            dense = (self.dense_vectors @ normalize(self.svd.transform(vector))[0]).clip(-1, 1)
        return sparse, dense


@lru_cache(maxsize=3)
def _index(sport: str) -> _SportIndex:
    return _SportIndex(sport)


def _ranking(scores: np.ndarray, limit: int = 30) -> list[int]:
    return sorted(range(len(scores)), key=lambda i: (-float(scores[i]), i))[:limit]


def _rrf(rankings: list[list[int]], k: int = 60) -> dict[int, float]:
    result: dict[int, float] = {}
    for ranking in rankings:
        for rank, index in enumerate(ranking, start=1):
            result[index] = result.get(index, 0.0) + 1 / (k + rank)
    return result


def _validate_request(query, sport, top_k):
    if sport not in SPORTS:
        raise ValueError("sport must be fitness, badminton or basketball")
    if not isinstance(query, str) or len(query) > 4000:
        raise ValueError("query must be text of at most 4000 characters")
    if isinstance(top_k, bool) or not isinstance(top_k, int) or not 1 <= top_k <= 10:
        raise ValueError("top_k must be between 1 and 10")


def _current_index(sport):
    with _write_lock:
        _refresh_corpus()
        return _index(sport)


def retrieve(query: str, sport: str, top_k: int = 5, *, verified_topic: str | None = None) -> dict:
    _validate_request(query, sport, top_k)
    return _retrieve(query.strip(), sport, top_k, verified_topic, perf_counter())


async def retrieve_async(query, sport, top_k=5, *, verified_topic=None, embedder, model, dimensions):
    _validate_request(query, sport, top_k)
    started = perf_counter()
    query = query.strip()
    index = _current_index(sport) if query else None
    dense = None
    if index is not None and index.chunks:
        try:
            dense = await _semantic_scores(index, query, embedder, model, dimensions)
        except Exception:
            pass
    return _retrieve(query, sport, top_k, verified_topic, started, index=index, dense=dense)


async def _semantic_scores(index, query, embedder, model, dimensions):
    global _embedding_lock, _embedding_loop
    runtime = Path(os.environ.get("SPORT_AGENT_RUNTIME_DIR", str(ROOT / "runtime")))
    path = runtime / "rag-embeddings-v1.json"
    metadata = {"corpus_hash": index.corpus_hash, "model": model, "dimensions": dimensions}

    def vectors(value, count):
        matrix = np.asarray(value["vectors"], dtype=float)
        if (value["model"], value["dimensions"]) != (model, dimensions) or matrix.shape != (count, dimensions) or not np.isfinite(matrix).all():
            raise ValueError("Invalid RAG embeddings")
        return matrix

    async def embed(texts):
        result = embedder(texts)
        if inspect.isawaitable(result):
            result = await result
        return vectors(result, len(texts))

    def read_cache():
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
            if value["corpus_hash"] == index.corpus_hash:
                return vectors(value, len(index.corpus_chunks))
        except (OSError, KeyError, TypeError, ValueError):
            pass
        return None

    key = (path, model, dimensions, hashlib.sha256(query.encode("utf-8")).digest())
    with _write_lock:
        query_vector = index.query_vectors.get(key)
    if query_vector is None:
        query_vector = (await embed([query]))[0]
        if not np.linalg.norm(query_vector):
            raise ValueError("Empty query embedding")
        with _write_lock:
            if len(index.query_vectors) >= 128:
                del index.query_vectors[next(iter(index.query_vectors))]
            index.query_vectors[key] = query_vector

    corpus_vectors = read_cache()
    if corpus_vectors is None:
        loop = asyncio.get_running_loop()
        if _embedding_loop is not loop:
            _embedding_lock, _embedding_loop = asyncio.Lock(), loop
        async with _embedding_lock:
            corpus_vectors = read_cache()
            if corpus_vectors is None:
                texts = [f"{chunk['title']}\n{chunk['text']}" for chunk in index.corpus_chunks]
                corpus_vectors = await embed(texts)
                temp = None
                try:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, suffix=".tmp", delete=False) as output:
                        temp = Path(output.name)
                        json.dump({**metadata, "vectors": corpus_vectors.tolist()}, output, separators=(",", ":"))
                    temp.replace(path)
                except OSError:
                    pass
                finally:
                    if temp:
                        try:
                            temp.unlink(missing_ok=True)
                        except OSError:
                            pass
    return (normalize(corpus_vectors[index.positions]) @ normalize(query_vector.reshape(1, -1))[0]).clip(-1, 1)


def _retrieve(query, sport, top_k, verified_topic, started, *, index=None, dense=None):
    semantic = dense is not None
    mode = SEMANTIC_MODE if semantic else MODE
    dense_mode = "bailian_embedding" if semantic else "local_lsa_fallback"
    if not query:
        return {"mode": mode, "evidence": [], "trace": [{
            "node": "retrieve", "status": "skipped", "duration_ms": 0,
            "summary": "检索问题为空，没有提供证据。", "input": {"sport": sport},
            "output": {"dense_mode": dense_mode},
        }]}

    index = index if index is not None else _current_index(sport)
    sparse, dense = index.scores(query, dense)
    sparse_ranking = _ranking(sparse)
    if semantic:
        sparse_ranking = [i for i in sparse_ranking if sparse[i] > 0]
        dense_ranking = [i for i in _ranking(dense, len(dense)) if dense[i] >= 0.50 or sparse[i] > 0]
    else:
        dense_ranking = _ranking(dense)
    fused = _rrf([sparse_ranking, dense_ranking])
    candidates = [
        i for i in sorted(fused, key=lambda i: (-fused[i], i))
        if (sparse[i] > 0 or (semantic and dense[i] >= 0.50))
        and (not verified_topic or is_teaching_source(index.chunks[i], verified_topic))
    ]
    if not semantic:
        candidates = candidates[:30]
    retrieval_ms = (perf_counter() - started) * 1000
    rerank_start = perf_counter()
    query_terms = set(_terms(query))
    max_sparse = float(sparse.max(initial=0)) or 1.0
    max_fused = max(fused.values(), default=1.0)
    ranked = []
    for i in candidates:
        title_terms = set(_terms(index.chunks[i]["title"]))
        title_overlap = len(query_terms & title_terms) / max(1, len(query_terms))
        score = (0.45 * fused[i] / max_fused + 0.30 * sparse[i] / max_sparse
                 + 0.15 * max(0, float(dense[i])) + 0.10 * title_overlap)
        ranked.append((i, score))
    ranked.sort(key=lambda pair: (-pair[1], index.chunks[pair[0]]["id"]))
    evidence = [{key: index.chunks[i][key] for key in ("id", "parent_id", "parent_title", "title", "text", "source", "verified", "review_status", "version", "category", "source_url", "media")}
                | {"score": round(score, 6)} for i, score in ranked[:top_k]]
    summarize = lambda ranking, scores: [
        {"id": index.chunks[i]["id"], "score": round(float(scores[i]), 6)} for i in ranking
    ]
    trace = [
        {"node": "retrieve", "status": "ok", "duration_ms": round(retrieval_ms, 2),
         "summary": f"按运动项目过滤后检索 {len(index.chunks)} 个块，BM25 与 {'百炼向量' if semantic else 'LSA'} 双路召回并 RRF 融合。",
         "input": {"query": query, "sport": sport, "candidate_limit": len(index.chunks) if semantic else 30},
         "output": {"mode": mode, "dense_mode": dense_mode, "sparse": summarize(sparse_ranking, sparse),
                    "dense": summarize(dense_ranking, dense),
                    "fused": [{"id": index.chunks[i]["id"], "score": round(fused[i], 6)} for i in candidates]}},
        {"node": "rerank", "status": "ok", "duration_ms": round((perf_counter() - rerank_start) * 1000, 2),
         "summary": f"轻量词面重排，选出 {len(evidence)} 条探索资料；不是 Cross-Encoder，也不是正确概率。",
         "input": {"candidate_count": len(candidates), "top_k": top_k},
         "output": {"method": f"rrf_45_bm25_30_{'embedding' if semantic else 'lsa'}_15_title_10", "selected": [e["id"] for e in evidence]}},
    ]
    return {"mode": mode, "evidence": evidence, "trace": trace}


def is_teaching_source(document: dict, topic: str) -> bool:
    title = document.get("parent_title", document["title"])
    return (document.get("verified") is True and document.get("review_status") == "source_checked"
            and bool(document.get("source_url")) and topic in title)


def knowledge_summary() -> dict:
    with _write_lock:
        _refresh_corpus()
        documents, chunks = _corpus()
    return {
        "mode": MODE,
        "documents": [{key: doc.get(key) for key in ("id", "sport", "title", "kind", "version", "source", "verified", "category", "source_url", "media", "review_status", "source_checked_at")}
                      | {"chunk_count": sum(c["parent_id"] == doc["id"] for c in chunks)} for doc in documents],
        "chunks": [dict(chunk) for chunk in chunks],
    }


def knowledge_document(document_id: str) -> dict | None:
    """Public learning detail; always return an independent value, not cached mutable state."""
    parent_id = document_id.split("::", 1)[0]
    with _write_lock:
        _refresh_corpus()
        document = next((d for d in _corpus()[0] if d["id"] == parent_id), None)
    return json.loads(json.dumps(document, ensure_ascii=False)) if document else None


def _safe_link(value: str) -> str:
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError("链接应为最多2048字符的HTTP/HTTPS地址")
    try:
        parsed = urlsplit(value)
        valid = parsed.scheme in {"https", "http"} and parsed.hostname and not parsed.username and not parsed.password
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("资料链接仅支持不含账户凭据的HTTP/HTTPS地址")
    return value


def normalize_document(data: dict) -> dict:
    if not isinstance(data, dict):
        raise ValueError("资料必须是对象")
    document_id = data.get("id")
    if not isinstance(document_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", document_id):
        raise ValueError("资料ID仅支持字母、数字、下划线和连字符")
    if data.get("sport") not in SPORTS:
        raise ValueError("请选择支持的运动项目")
    for key, maximum in (("title", 200), ("body", 40000), ("source", 1000)):
        if not isinstance(data.get(key), str) or not data[key].strip() or len(data[key]) > maximum:
            raise ValueError(f"{key}不能为空且长度不能超过{maximum}")
    category = data.get("category")
    if not isinstance(category, list) or not 1 <= len(category) <= 6 or any(not isinstance(v, str) or not v.strip() or len(v) > 80 for v in category):
        raise ValueError("分类应包含1至6个非空层级")
    source_url = _safe_link(data.get("source_url", ""))
    media = data.get("media", [])
    if not isinstance(media, list) or len(media) > 12:
        raise ValueError("媒体链接最多12项")
    clean_media = []
    for item in media:
        if not isinstance(item, dict) or item.get("type") not in {"image", "video", "article"}:
            raise ValueError("媒体类型仅支持image、video、article")
        if not isinstance(item.get("title"), str) or not item["title"].strip() or len(item["title"]) > 200:
            raise ValueError("媒体标题不能为空或超过200字符")
        clean_media.append({"type": item["type"], "title": item["title"], "url": _safe_link(item.get("url", "")), "access_note": str(item.get("access_note", ""))[:500]})
    return {"id": document_id, "sport": data["sport"], "title": data["title"].strip(),
            "body": data["body"].strip(), "source": data["source"].strip(), "source_url": source_url,
            "category": [value.strip() for value in category], "media": clean_media,
            "kind": "guide", "verified": False, "review_status": "not_professionally_reviewed"}


def preserve_document_review(document: dict, data: dict, old: dict | None) -> None:
    if not old:
        return
    document["kind"] = old.get("kind", document["kind"])
    downgrade = data.get("verified") is False or data.get("review_status") == "not_professionally_reviewed"
    if downgrade:
        document.pop("source_checked_at", None)
        return
    for key in ("verified", "review_status", "source_checked_at"):
        if key in old:
            document[key] = old[key]


def save_document(data: dict) -> dict:
    normalized = normalize_document(data)
    document_id = normalized["id"]
    with _write_lock:
        documents = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        old = next((d for d in documents if d["id"] == document_id), {})
        document = {**old, **normalized, "version": str(data.get("version", old.get("version", "admin-edit")))[:80]}
        preserve_document_review(document, data, old)
        documents = [document if d["id"] == document_id else d for d in documents]
        if not old:
            documents.append(document)
        # Replace only after a complete write; readers never see a truncated corpus.
        filename = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=DATA_PATH.parent, suffix=".tmp", delete=False) as output:
                filename = output.name
                json.dump(documents, output, ensure_ascii=False, indent=2)
                output.flush()
                os.fsync(output.fileno())
            os.replace(filename, DATA_PATH)
        finally:
            if filename and os.path.exists(filename):
                os.unlink(filename)
        _corpus.cache_clear()
        _index.cache_clear()
    return json.loads(json.dumps(document, ensure_ascii=False))
