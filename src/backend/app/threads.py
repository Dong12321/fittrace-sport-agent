"""Private, request-scoped conversations. The log remains the source of truth."""
from copy import copy
import json
import re
from uuid import uuid4

RECENT = 4
PAGE = 40
THREAD_ID = r"^(?:new|legacy|[a-f0-9]{32})$"
SCOPE = """user_id=? AND json_extract(body,'$.sport')=?
    AND coalesce(json_extract(body,'$.knowledge_mode'),'rag')=?
    AND coalesce(json_extract(body,'$.thread_id'),'legacy')=?"""
SCHEMA = """
    CREATE INDEX IF NOT EXISTS chat_turn_order ON runs(
        user_id, json_extract(body,'$.sport'), coalesce(json_extract(body,'$.knowledge_mode'),'rag'),
        coalesce(json_extract(body,'$.thread_id'),'legacy'), created_at);
    CREATE INDEX IF NOT EXISTS chat_draft_turn ON runs(user_id,json_extract(body,'$.draft_plan.id'))
        WHERE json_extract(body,'$.draft_plan.id') IS NOT NULL;
    CREATE TABLE IF NOT EXISTS chat_threads (
        user_id TEXT NOT NULL, sport TEXT NOT NULL, mode TEXT NOT NULL, id TEXT NOT NULL,
        title TEXT NOT NULL, updated_at TEXT NOT NULL, through INTEGER NOT NULL DEFAULT 0,
        digest TEXT NOT NULL DEFAULT '[]', PRIMARY KEY (user_id,sport,mode,id)
    );
"""
KEY = "user_id=? AND sport=? AND mode=? AND id=?"


def excerpt(value, size):
    value = re.sub(r"\s+", " ", value or "").strip()
    return value if len(value) <= size else value[:size-1] + "…"


def title_for(message):
    if re.search(r"流式(?:输出|回答|生成)|(?:输出|回答).{0,12}流式", message):
        return "流式输出与长文展示" if re.search(r"长|多|字数|详细", message) else "关于流式输出"
    if re.search(r"停练|没健身|没练|停训", message) and re.search(r"复健|恢复训练|复训", message):
        return "停练后如何恢复训练"
    text = re.sub(r"^(?:你好[，, ]*|麻烦|请|可以|帮我|给我|我想要?)+", "", message.strip())
    return excerpt(text or message, 36) or "新对话"


def salient_text(value):
    """Preserve the request and a later correction/constraint even in a long message."""
    if len(value) <= 150:
        return excerpt(value, 150)
    sentences = re.split(r"[。！？\n]", value)
    priority = next((s.strip() for s in reversed(sentences) if re.search(
        r"改为|改成|更正|其实|限制|不吃|过敏|记住|叫做|代号|习惯|偏好|不要|只想|目标是", s)), "")
    return excerpt(value, 76) + " " + excerpt(priority or value[-72:], 72)


def digest_turn(run):
    # Extract only visible content. No tool inputs, grants, tentative plans or internal traces.
    text = salient_text(run.get("display_message") or run.get("message") or "")
    if run.get("workflow") or run.get("tool_action") or run.get("rule_proposal"):
        return {"request": text}
    return {"request": text, "reply": excerpt(run.get("answer"), 112)}


def recent_pairs(runs):
    """Continuation clicks update a turn. They do not consume a second memory slot."""
    pairs, hidden = [], set()
    for run in runs:
        if run.get("status") == "failed":
            continue
        if run.get("continuation_of"):
            hidden.add(run["continuation_of"])
        if run["run_id"] in hidden:
            continue
        pairs.append({"message": (run.get("display_message") or run.get("message") or "")[:4000],
                      "answer": (run.get("answer") or "")[:3200]})
        if len(pairs) == RECENT:
            break
    return pairs[::-1]


class ConversationStore:
    thread_id = None  # Old API clients share only the pre-thread conversation.

    def in_thread(self, identifier):
        scoped = copy(self)
        if identifier == "new":
            identifier = uuid4().hex
        if identifier is not None and not re.fullmatch(THREAD_ID, identifier):
            raise ValueError("无效的对话标识。")
        scoped.thread_id = identifier
        return scoped

    def _scope(self, sport, mode):
        return self.user_id, sport, mode or "rag", self.thread_id or "legacy"

    def legacy_history(self):
        with self.connection() as db:
            return [json.loads(r[0]) for r in db.execute("""SELECT body FROM runs WHERE user_id=?
                AND coalesce(json_extract(body,'$.thread_id'),'legacy')='legacy'
                ORDER BY created_at DESC,rowid DESC LIMIT 30""", (self.user_id,))]

    def chat_history(self, sport, mode, limit=30, before=None):
        scope = self._scope(sport, mode)
        with self.connection() as db:
            cursor, args = "", ()
            if before:
                row = db.execute(f"SELECT created_at, rowid FROM runs WHERE {SCOPE} AND id=?",
                                 (*scope, before)).fetchone()
                if not row:
                    raise KeyError(before)
                cursor, args = " AND (created_at, rowid) < (?,?)", tuple(row)
            rows = db.execute(f"""SELECT body FROM runs WHERE {SCOPE} {cursor}
                ORDER BY created_at DESC, rowid DESC LIMIT ?""", (*scope, *args, limit))
            return [json.loads(r[0]) for r in rows]

    def thread_list(self, sport, mode):
        key = (self.user_id, sport, mode)
        with self.connection() as db:
            rows = [dict(r) for r in db.execute("""SELECT id,title,updated_at FROM chat_threads
                        WHERE user_id=? AND sport=? AND mode=? ORDER BY updated_at DESC""", key)]
            if not any(r["id"] == "legacy" for r in rows):
                legacy = db.execute(f"SELECT max(created_at) FROM runs WHERE {SCOPE}",
                                    (*key, "legacy")).fetchone()[0]
                if legacy:
                    rows.append(dict(id="legacy", title="以往对话", updated_at=legacy))
                    rows.sort(key=lambda r: r["updated_at"], reverse=True)
        return rows

    def rename_thread(self, identifier, sport, mode, title):
        title = excerpt(title, 60)
        if not title:
            raise ValueError("请填写对话名称。")
        scope = self.user_id, sport, mode, identifier
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            last = db.execute(f"SELECT max(created_at) FROM runs WHERE {SCOPE}", scope).fetchone()[0]
            if not last:
                raise KeyError(identifier)
            db.execute("""INSERT INTO chat_threads(user_id,sport,mode,id,title,updated_at)
                VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,sport,mode,id) DO UPDATE SET title=excluded.title""",
                (*scope, title, last))
        return title

    def draft_still_safe(self, db, plan, profile):
        # A stale browser must not adopt a draft after new information invalidates it.
        row = db.execute("""SELECT body,created_at FROM runs WHERE user_id=?
            AND json_extract(body,'$.draft_plan.id') IS NOT NULL
            AND json_extract(body,'$.draft_plan.id')=?""", (self.user_id, plan["id"])).fetchone()
        if not row:
            return True
        run = json.loads(row[0])
        if not run.get("thread_id"):
            return True
        saved = (run.get("context_snapshot") or {}).get("profile", {})
        if profile.get("injury_status") != saved.get("injury_status"):
            return False
        scope = self.user_id, plan["sport"], run.get("knowledge_mode", "rag"), run["thread_id"]
        symptom = db.execute(f"""SELECT 1 FROM runs WHERE {SCOPE} AND created_at>?
            AND json_extract(body,'$.intent')='safety' LIMIT 1""", (*scope, row[1])).fetchone()
        feedback = db.execute("""SELECT 1 FROM sessions WHERE user_id=? AND created_at>?
            AND json_extract(body,'$.sport')=? AND json_extract(body,'$.pain') IN ('injury','discomfort')
            LIMIT 1""", (self.user_id, row[1], plan["sport"])).fetchone()
        return not (symptom or feedback)

    def latest_health_turn(self, sport, mode):
        # Safety state is independent of the rolling summary. Never infer clearance
        # from an excerpt, from silence or from another conversation.
        with self.connection() as db:
            row = db.execute(f"""SELECT body FROM runs WHERE {SCOPE}
                AND coalesce(json_extract(body,'$.status'),'')!='failed'
                AND (json_extract(body,'$.intent')='safety'
                     OR json_extract(body,'$.workflow.sources.injury_status')='user_message')
                ORDER BY created_at DESC,rowid DESC LIMIT 1""", self._scope(sport, mode)).fetchone()
        return json.loads(row[0]) if row else {}

    def thread_digest(self, sport, mode, question=""):
        scope = self._scope(sport, mode)
        with self.connection() as db:
            row = db.execute(f"SELECT through,digest FROM chat_threads WHERE {KEY}", scope).fetchone()
            if not row:
                return []
            digest = json.loads(row[1])
            # A specific backward reference can retrieve an older user utterance
            # dropped from the bounded summary. Never replay a past action or tool.
            if row[0] and re.search(r"之前|还记得|先前|前面|曾经|上文|以前说|上次聊|上回聊", question):
                words = re.sub(r"之前|还记得|先前|前面|我说过|提到过|曾经|上文|以前说|是什么|哪个|多少|什么|那个|那次|你说|聊天|问题", " ", question[:160])
                terms = set(re.findall(r"[a-zA-Z0-9]{3,}", words))
                terms.update(re.findall(r"(?=([一-鿿]{2}))", words))
                if terms:
                    candidates = db.execute(f"""SELECT json_extract(body,'$.message') FROM runs
                        WHERE {SCOPE} AND rowid<=? AND json_extract(body,'$.continuation_of') IS NULL
                        AND coalesce(json_extract(body,'$.status'),'')!='failed'
                        ORDER BY created_at DESC,rowid DESC LIMIT 250""", (*scope, row[0]))
                    ranked = ((sum(t in (val[0] or "") for t in terms), val[0]) for val in candidates)
                    score, match = max(ranked, key=lambda item:item[0], default=(0, None))
                    if score and not any(d.get("request") == match for d in digest):
                        digest.append(dict(recalled=True, request=excerpt(match, 420)))
            return digest

    def remember_turn(self, db, result):
        if not result.get("sport"):
            return
        scope = self._scope(result["sport"], result.get("knowledge_mode"))
        title = title_for(result.get("message", "")) if self.thread_id and self.thread_id != "legacy" else "以往对话"
        db.execute("""INSERT INTO chat_threads(user_id,sport,mode,id,title,updated_at)
            VALUES(?,?,?,?,?,?) ON CONFLICT(user_id,sport,mode,id)
            DO UPDATE SET updated_at=excluded.updated_at""", (*scope, title, result["created_at"]))
        # Find the oldest of the four live requests. Everything *before* it can be
        # summarized. A click, retry or failed response never advances the boundary.
        edge = db.execute(f"""SELECT rowid FROM runs WHERE {SCOPE}
            AND json_extract(body,'$.continuation_of') IS NULL
            AND coalesce(json_extract(body,'$.status'),'')!='failed'
            ORDER BY created_at DESC, rowid DESC LIMIT 1 OFFSET ?""", (*scope, RECENT-1)).fetchone()
        if not edge:
            return
        through, raw = db.execute(f"SELECT through,digest FROM chat_threads WHERE {KEY}", scope).fetchone()
        if through >= edge[0]-1:
            return
        digest = json.loads(raw)
        rows = db.execute(f"""SELECT body FROM runs WHERE {SCOPE} AND rowid>? AND rowid<?
            AND coalesce(json_extract(body,'$.status'),'')!='failed' ORDER BY rowid""",
            (*scope, through, edge[0]))
        for row in rows:
            run = json.loads(row[0])
            if run.get("continuation_of") and digest:
                digest.pop()
            digest.append(digest_turn(run))
            if len(digest) > 12:
                del digest[1]  # Keep the opening request plus the latest condensed turns.
        db.execute(f"UPDATE chat_threads SET through=?,digest=? WHERE {KEY}",
                   (edge[0]-1, json.dumps(digest, ensure_ascii=False), *scope))
