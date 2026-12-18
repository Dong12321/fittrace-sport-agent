"""Local wiki of full pages, explicit links and immutable revision snapshots."""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from time import perf_counter

from rag.retrieval import _terms, is_teaching_source, normalize_document, preserve_document_review

ROOT = Path(__file__).resolve().parent
SEED = ROOT / "data" / "exploration_cards.json"
LINKS = {
    "FT-001": ["FT-006"], "FT-002": ["FT-003", "FT-004"],
    "FT-003": ["FT-002", "FT-004"], "FT-004": ["FT-005", "FT-006"],
    "FT-005": ["FT-004", "FT-006"], "FT-006": ["FT-005", "FT-001"],
    "BA-001": ["BA-003", "BA-004"], "BA-002": ["BA-003", "BA-006"],
    "BA-003": ["BA-002", "BA-001"], "BA-004": ["BA-005", "BA-001"],
    "BA-005": ["BA-004"], "BA-006": ["BA-002", "BA-003"],
    "BB-001": ["BB-002"], "BB-002": ["BB-001"],
}
MODE = "Wiki 页面检索（标题、分类与正文）"


def _now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def _connect():
    path = Path(os.environ.get("SPORT_AGENT_WIKI_DB", str(ROOT / "runtime" / "knowledge-wiki.sqlite3")))
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=15)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("CREATE TABLE IF NOT EXISTS wiki_revisions (page_id TEXT NOT NULL, revision INTEGER NOT NULL, sport TEXT NOT NULL, updated_at TEXT NOT NULL, document TEXT NOT NULL, PRIMARY KEY(page_id, revision))")
            if db.execute("SELECT 1 FROM wiki_revisions LIMIT 1").fetchone() is None:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM wiki_revisions LIMIT 1").fetchone() is None:
                    seeds = json.loads(SEED.read_text(encoding="utf-8"))
                    now = _now()
                    for page in seeds:
                        page["links"] = LINKS.get(page["id"], [])
                        db.execute("INSERT INTO wiki_revisions VALUES (?,1,?,?,?)", (page["id"], page["sport"], now, json.dumps(page, ensure_ascii=False)))
            _upgrade_clear_seed(db)
        yield db
    finally:
        db.close()


def _page(row):
    return {**json.loads(row["document"]), "revision": row["revision"], "updated_at": row["updated_at"], "knowledge_mode": "wiki"}


def _upgrade_clear_seed(db):
    # Only the shipped revision is updated. Admin edits and historical revisions stay addressable.
    row = db.execute("SELECT * FROM wiki_revisions WHERE page_id='BA-003' ORDER BY revision DESC LIMIT 1").fetchone()
    if not row or row["revision"] != 1:
        return
    old = json.loads(row["document"])
    if old.get("version") != "2026-11-06.2" or old.get("title") != "头顶击球的发力顺序：先到位，再连贯击球":
        return
    page = next(item for item in json.loads(SEED.read_text(encoding="utf-8")) if item["id"] == "BA-003")
    if not is_teaching_source(page, "高远球"):
        return
    page["links"] = old.get("links", LINKS["BA-003"])
    db.execute("""
        INSERT OR IGNORE INTO wiki_revisions
        SELECT ?,2,?,?,? WHERE NOT EXISTS (
            SELECT 1 FROM wiki_revisions WHERE page_id=? AND revision>1
        )
    """, (page["id"], page["sport"], _now(), json.dumps(page, ensure_ascii=False), page["id"]))


def _pages(db):
    return [_page(row) for row in db.execute("SELECT * FROM wiki_revisions WHERE (page_id, revision) IN (SELECT page_id, MAX(revision) FROM wiki_revisions GROUP BY page_id) ORDER BY page_id")]


def knowledge_summary():
    with _connect() as db:
        return {"mode": MODE, "documents": [{k: v for k, v in page.items() if k != "body"} for page in _pages(db)]}


def knowledge_document(page_id, revision=None):
    with _connect() as db:
        rows = db.execute("SELECT * FROM wiki_revisions WHERE page_id=? ORDER BY revision DESC", (page_id,)).fetchall()
        row = next((row for row in rows if revision is None or row["revision"] == revision), None)
        if row is None:
            return None
        page = _page(row)
        titles = {item["id"]: item["title"] for item in _pages(db)}
        page["related_pages"] = [{"id": link, "title": titles[link]} for link in page["links"] if link in titles]
        page["revisions"] = [{"revision": item["revision"], "updated_at": item["updated_at"]} for item in rows[:20]]
        return page


def save_document(data):
    page = normalize_document(data)
    links = data.get("links", [])
    if not isinstance(links, list) or len(links) > 12 or any(not isinstance(link, str) for link in links):
        raise ValueError("关联页面须为至多 12 个页面编号。")
    page_id = page["id"]
    with _connect() as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = {item["id"]: item for item in _pages(db)}
        current = existing.get(page_id)
        current_revision = current["revision"] if current else 0
        if data.get("revision") != current_revision:
            raise ValueError("页面已有更新，请重新打开后编辑。")
        if current and current["sport"] != page["sport"]:
            raise ValueError("已有页面的专项不可更改。")
        if any(link == page_id or link not in existing or existing[link]["sport"] != page["sport"] for link in links):
            raise ValueError("关联页面必须存在、属于同一专项，且不能指向自身。")
        preserve_document_review(page, data, current)
        page["links"] = list(dict.fromkeys(links))
        revision, updated_at = current_revision + 1, _now()
        db.execute("INSERT INTO wiki_revisions VALUES (?,?,?,?,?)", (page_id, revision, page["sport"], updated_at, json.dumps(page, ensure_ascii=False)))
        return {**page, "revision": revision, "updated_at": updated_at, "knowledge_mode": "wiki"}


def retrieve(query, sport, top_k=3, *, verified_topic=None):
    started = perf_counter()
    query_terms = set(_terms(query))
    ranked = []
    with _connect() as db:
        pages = {page["id"]: page for page in _pages(db) if page["sport"] == sport
                 and (not verified_topic or is_teaching_source(page, verified_topic))}
    for page in pages.values():
        headings = " ".join(re.findall(r"(?m)^##\s+(.+)$", page["body"]))
        topic_hits = len(query_terms & set(_terms(page["title"] + " " + " ".join(page["category"][1:]))))
        heading_hits = len(query_terms & set(_terms(headings)))
        body_hits = len(query_terms & set(_terms(page["body"])))
        if topic_hits or body_hits >= 2:
            score = 6 * topic_hits + 2 * heading_hits + body_hits
            ranked.append((score, page))
    ranked.sort(key=lambda item: (-item[0], item[1]["id"]))
    direct = [(score, page, None) for score, page in ranked[:top_k]]
    linked = []
    seen = {page["id"] for _, page, _ in direct}
    parents = direct if len(direct) < top_k else direct[:1]
    for _, parent, _ in parents:
        for link in parent.get("links", []):
            if link in seen or link not in pages:
                continue
            if len(direct) + len(linked) >= top_k:
                if linked or len(direct) <= 1:
                    break
                direct = direct[:-1]
            linked.append((0, pages[link], parent["id"]))
            seen.add(link)
    evidence = []
    for score, page, via in direct + linked:
        text = page["body"]
        if len(text) > 6000:
            text = text[:6000] + "\n（余下正文可在 Wiki 页面查看。）"
        evidence.append({"id": page["id"], "parent_id": page["id"], "parent_title": page["title"],
                         "title": page["title"], "text": text, "source": page["source"], "source_url": page["source_url"],
                         "category": page["category"], "verified": page.get("verified", False),
                         "review_status": page.get("review_status"), "media": page.get("media", []),
                         "knowledge_mode": "wiki", "revision": page["revision"], "score": score})
        if via is not None:
            evidence[-1]["via_link_from"] = via
    return {"mode": MODE, "evidence": evidence, "trace": [{
        "node": "wiki_retrieve", "status": "ok", "duration_ms": round((perf_counter() - started) * 1000, 2),
        "summary": "按相关性检索页面并补充一跳关联资料",
        "output": {"direct_count": len(direct), "linked_count": len(linked)},
    }]}
