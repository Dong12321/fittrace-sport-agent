import json
import hashlib
import hmac
import math
import secrets
import time
import os
import sqlite3
from collections import Counter
from contextlib import contextmanager, nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from project_paths import runtime_dir
from .models import Profile
from .threads import ConversationStore, SCHEMA
from .plan_limits import PlanLimitError, check_block, check_equipment
from .tracing import trace


def now():
    return datetime.now(timezone.utc).isoformat()


def _run_latency(run):
    meta = run.get("trace_meta") or {}
    duration = meta.get("duration_ms")
    if type(duration) in (int, float) and math.isfinite(duration) and duration >= 0:
        return duration
    steps = run.get("trace") or []
    starts = [step["start_ms"] for step in steps if isinstance(step.get("start_ms"), (int, float))]
    ends = [step["end_ms"] for step in steps if isinstance(step.get("end_ms"), (int, float))]
    start = meta.get("start_ms", min(starts, default=None))
    end = next((step["end_ms"] for step in reversed(steps)
                if step.get("node") in {"persist", "tool_interrupt"} and isinstance(step.get("end_ms"), (int, float))),
               max(ends, default=None))
    if isinstance(start, (int, float)) and end is not None and math.isfinite(end - start) and end >= start:
        return end - start
    return None


def _percentile(ordered, fraction):
    position = (len(ordered) - 1) * fraction
    lower = math.floor(position)
    return round(ordered[lower] + (ordered[math.ceil(position)] - ordered[lower]) * (position - lower), 2)


class Conflict(ValueError):
    pass


class InvalidInvite(ValueError):
    pass


class Store(ConversationStore):
    """Owner-scoped data with transactional writes and legacy-data adoption."""

    def __init__(self, path=None, user_id="legacy"):
        self.user_id = user_id
        default = runtime_dir() / "state.sqlite3"
        self.path = Path(path or os.environ.get("SPORT_AGENT_DB", str(default))).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS profile (id INTEGER PRIMARY KEY CHECK(id=1), body TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS plans (id TEXT PRIMARY KEY, body TEXT NOT NULL, base_version INTEGER NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions (id TEXT PRIMARY KEY, idem TEXT UNIQUE NOT NULL, request TEXT NOT NULL, body TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, body TEXT NOT NULL, created_at TEXT NOT NULL);
            """)
            db.execute("INSERT OR IGNORE INTO profile VALUES (1, ?)", (json.dumps(Profile().model_dump(), ensure_ascii=False),))
            db.executescript("""
                CREATE TABLE IF NOT EXISTS users (id TEXT PRIMARY KEY, username TEXT UNIQUE COLLATE NOCASE NOT NULL, password_hash TEXT NOT NULL, salt TEXT NOT NULL, role TEXT NOT NULL, selected_sport TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS invite_codes (
                    code TEXT PRIMARY KEY, label TEXT NOT NULL DEFAULT '', max_uses INTEGER NOT NULL DEFAULT 1,
                    used_count INTEGER NOT NULL DEFAULT 0, created_by TEXT NOT NULL, created_at TEXT NOT NULL,
                    expires_at REAL, revoked INTEGER NOT NULL DEFAULT 0
                );
                CREATE TABLE IF NOT EXISTS daily_chat_usage (
                    user_id TEXT NOT NULL, utc_day TEXT NOT NULL, used_count INTEGER NOT NULL,
                    PRIMARY KEY (user_id, utc_day)
                );
                CREATE TABLE IF NOT EXISTS auth_window (bucket TEXT NOT NULL, at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS auth_window_bucket ON auth_window(bucket, at);
                CREATE INDEX IF NOT EXISTS auth_window_time ON auth_window(at);
                CREATE TABLE IF NOT EXISTS model_requests (
                    utc_day TEXT NOT NULL, bucket TEXT NOT NULL, used INTEGER NOT NULL,
                    PRIMARY KEY (utc_day, bucket)
                );
                CREATE TABLE IF NOT EXISTS auth_sessions (token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS sport_profiles (user_id TEXT NOT NULL,sport TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(user_id,sport));
                CREATE TABLE IF NOT EXISTS chat_rules (
                    user_id TEXT NOT NULL, sport TEXT NOT NULL, version INTEGER NOT NULL, body TEXT NOT NULL,
                    PRIMARY KEY(user_id, sport)
                );
                CREATE TABLE IF NOT EXISTS equipment (id TEXT PRIMARY KEY,user_id TEXT NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS equipment_images (id TEXT PRIMARY KEY,user_id TEXT NOT NULL,content BLOB NOT NULL,media_type TEXT NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS session_keys (user_id TEXT NOT NULL,idem TEXT NOT NULL,request TEXT NOT NULL,body TEXT NOT NULL,PRIMARY KEY(user_id,idem));
                CREATE TABLE IF NOT EXISTS evaluation_batches (id TEXT PRIMARY KEY, summary TEXT NOT NULL, report TEXT NOT NULL, created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS run_evaluations (run_id TEXT PRIMARY KEY,evaluator_id TEXT NOT NULL,body TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS mobile_pairings (code_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS mobile_sessions (token_hash TEXT PRIMARY KEY,user_id TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS regression_cases (id TEXT PRIMARY KEY,source_run_id TEXT NOT NULL,body TEXT NOT NULL,active INTEGER NOT NULL,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS llm_usage_ledger (
                    id TEXT PRIMARY KEY, run_id TEXT NOT NULL, user_id TEXT NOT NULL,
                    stage TEXT NOT NULL, model TEXT NOT NULL, status TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0, completion_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0, duration_ms REAL NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_usage_created ON llm_usage_ledger(created_at);
                CREATE INDEX IF NOT EXISTS idx_usage_run ON llm_usage_ledger(run_id);
            """)
            db.execute("BEGIN IMMEDIATE")
            for table in ("plans", "sessions", "runs"):
                columns = {r[1] for r in db.execute(f"PRAGMA table_info({table})")}
                if "user_id" not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN user_id TEXT NOT NULL DEFAULT 'legacy'")
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    db.execute(statement)
            legacy = json.loads(db.execute("SELECT body FROM profile WHERE id=1").fetchone()[0])
            db.execute("INSERT OR IGNORE INTO sport_profiles VALUES (?,?,?)", ("legacy", legacy["sport"], json.dumps(legacy,ensure_ascii=False)))


    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA busy_timeout=15000")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def profile(self, sport=None):
        with self.connection() as db:
            user = db.execute("SELECT selected_sport FROM users WHERE id=?", (self.user_id,)).fetchone()
            sport = sport or (user[0] if user else json.loads(db.execute("SELECT body FROM profile WHERE id=1").fetchone()[0])["sport"])
            row = db.execute("SELECT body FROM sport_profiles WHERE user_id=? AND sport=?", (self.user_id,sport)).fetchone()
            if row:
                return json.loads(row[0])
            return Profile(sport=sport).model_dump()

    def save_profile(self, profile):
        profile = Profile.model_validate(profile).model_dump()
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO sport_profiles VALUES (?,?,?)", (self.user_id,profile["sport"],json.dumps(profile,ensure_ascii=False)))
            db.execute("UPDATE users SET selected_sport=? WHERE id=?", (profile["sport"],self.user_id))
            if self.user_id == "legacy":
                db.execute("UPDATE profile SET body=? WHERE id=1", (json.dumps(profile,ensure_ascii=False),))
        return profile

    def select_sport(self, sport):
        if sport not in ("fitness","badminton","basketball"):
            raise ValueError("未知运动项目")
        current=self.profile()
        with self.connection() as db:
            row=db.execute("SELECT body FROM sport_profiles WHERE user_id=? AND sport=?",(self.user_id,sport)).fetchone()
        return self.save_profile(json.loads(row[0]) if row else Profile(sport=sport,name=current["name"]).model_dump())

    def _chat_rules(self, db, sport):
        row = db.execute("SELECT version,body FROM chat_rules WHERE user_id=? AND sport=?",
                         (self.user_id, sport)).fetchone()
        return {"version": row[0], "values": json.loads(row[1])} if row else {"version": 0, "values": {}}

    def chat_rules(self, sport):
        with self.connection() as db:
            return self._chat_rules(db, sport)

    def confirm_rule(self, run_id, sport, mode):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM runs WHERE id=? AND user_id=?", (run_id, self.user_id)).fetchone()
            run = json.loads(row[0]) if row else {}
            proposal = run.get("rule_proposal")
            if (not proposal or run.get("sport") != sport or run.get("knowledge_mode") != mode
                    or self.profile()["sport"] != sport or self._chat_rules(db, sport)["version"] != proposal["version"]):
                raise Conflict("个人规则已更新，请重新核对。")
            db.execute("INSERT OR REPLACE INTO chat_rules VALUES (?,?,?,?)",
                       (self.user_id, sport, proposal["version"] + 1, json.dumps(proposal["values"], ensure_ascii=False)))
            return proposal["description"]

    def _active(self, db, sport=None):
        sport = sport or self.profile()["sport"]
        rows = db.execute("SELECT body FROM plans WHERE user_id=? ORDER BY created_at DESC, rowid DESC",(self.user_id,)).fetchall()
        return next((p for row in rows if (p := json.loads(row[0]))["status"] == "active" and p["sport"] == sport), None)

    def active_plan(self, sport=None):
        with self.connection() as db:
            return self._active(db,sport)

    def sessions(self, limit=100, *, sport=None):
        with self.connection() as db:
            if sport:
                return [json.loads(r[0]) for r in db.execute(
                    "SELECT body FROM sessions WHERE user_id=? AND json_extract(body, '$.sport')=? "
                    "ORDER BY created_at DESC,rowid DESC LIMIT ?", (self.user_id, sport, limit))]
            return [json.loads(r[0]) for r in db.execute("SELECT body FROM sessions WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?", (self.user_id,limit))]

    def runs(self, limit=30):
        with self.connection() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT body FROM runs WHERE user_id=? ORDER BY created_at DESC, rowid DESC LIMIT ?", (self.user_id,limit))]

    def run(self, run_id):
        with self.connection() as db:
            row = db.execute("SELECT body FROM runs WHERE id=? AND user_id=?", (run_id,self.user_id)).fetchone()
        return json.loads(row[0]) if row else None

    def _check_selection(self, db, run_id, sport, mode):
        if self.profile()["sport"] != sport:
            raise Conflict("训练项目已切换，请查看当前对话。")
        head = db.execute("""
            SELECT id, body FROM runs WHERE user_id=? AND json_extract(body,'$.sport')=?
                AND COALESCE(json_extract(body,'$.knowledge_mode'),'rag')=?
                AND coalesce(json_extract(body,'$.thread_id'),'legacy')=?
                AND COALESCE(json_extract(body,'$.status'),'') != 'failed'
            ORDER BY created_at DESC,rowid DESC LIMIT 1""", self._scope(sport, mode)).fetchone()
        if not head or head[0] != run_id:
            raise Conflict("这张卡片已过期，请查看当前对话。")
        return head

    @contextmanager
    def claim_selection(self, run_id, mode):
        """One pending sheet per conversation head, even with concurrent tabs/workers."""
        sport = self.profile()["sport"]
        token = uuid4().hex
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            head = self._check_selection(db, run_id, sport, mode)
            db.execute("CREATE TABLE IF NOT EXISTS selection_locks (id TEXT PRIMARY KEY, token TEXT, expires INTEGER)")
            acquired = db.execute("""
                INSERT INTO selection_locks VALUES (?, ?, strftime('%s','now') + 300)
                ON CONFLICT(id) DO UPDATE SET token=excluded.token,expires=excluded.expires
                WHERE selection_locks.expires < CAST(strftime('%s','now') AS INTEGER)
            """, (run_id, token))
            if not acquired.rowcount:
                raise Conflict("正在处理这次选择，请稍候。")
        try:
            yield json.loads(head[1])
        finally:
            with self.connection() as db:
                db.execute("DELETE FROM selection_locks WHERE id=? AND token=?", (run_id, token))

    def save_run(self, result, *, usage_entries=None):
        result = dict(result, created_at=now())
        if self.thread_id:
            result["thread_id"] = self.thread_id
        with self.connection() as db:
            db.execute("INSERT INTO runs (id,body,created_at,user_id) VALUES (?,?,?,?)", (result["run_id"], json.dumps(result, ensure_ascii=False), result["created_at"],self.user_id))
            self.remember_turn(db, result)
            if usage_entries:
                self.record_usage(usage_entries, connection=db)
        return result

    def record_usage(self, entries: list[dict], *, connection=None):
        with (self.connection() if connection is None else nullcontext(connection)) as db:
            db.executemany("""
                INSERT INTO llm_usage_ledger (id,run_id,user_id,stage,model,status,prompt_tokens,
                    completion_tokens,total_tokens,duration_ms,created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(id) DO NOTHING
            """, [(entry.get("id") or uuid4().hex, entry["run_id"], self.user_id,
                   entry["stage"], entry["model"], entry["status"], entry.get("prompt_tokens", 0),
                   entry.get("completion_tokens", 0), entry.get("total_tokens", 0),
                   entry.get("duration_ms", 0), entry.get("created_at") or now()) for entry in entries])

    def metrics(self, days: int = 7) -> dict:
        today = datetime.fromisoformat(now()).date()
        first_day = today - timedelta(days=days - 1)
        window = (first_day.isoformat(), (today + timedelta(days=1)).isoformat())
        daily = {}
        for offset in range(days):
            day = (first_day + timedelta(days=offset)).isoformat()
            daily[day] = {"day": day, "runs": 0, "failed_runs": 0, "total_tokens": 0}
        intents = Counter()
        latencies = []
        total = completed = failed = tool_failures = 0
        with self.connection() as db:
            db.execute("BEGIN")
            for row in db.execute("SELECT body,created_at FROM runs WHERE created_at>=? AND created_at<?", window):
                run = json.loads(row["body"])
                status = run.get("status")
                total += 1
                completed += status in {"completed", "ready"}
                failed += status == "failed"
                day = daily.get(row["created_at"][:10])
                if day:
                    day["runs"] += 1
                    day["failed_runs"] += status == "failed"
                latency = _run_latency(run)
                if latency is not None:
                    latencies.append(latency)
                for step in run.get("trace") or []:
                    if step.get("node") == "intent":
                        method = (step.get("output") or {}).get("method")
                        if method:
                            intents[method] += 1
                    elif step.get("node") == "tool_call" and step.get("status") == "error":
                        tool_failures += 1
            stages = db.execute("""
                SELECT stage, COUNT(*) AS calls, SUM(status != 'ok') AS failures,
                       ROUND(AVG(duration_ms), 2) AS avg_duration_ms, SUM(prompt_tokens) AS prompt,
                       SUM(completion_tokens) AS completion, SUM(total_tokens) AS total_tokens
                FROM llm_usage_ledger WHERE created_at>=? AND created_at<? GROUP BY stage ORDER BY stage
            """, window).fetchall()
            for row in db.execute("""
                SELECT substr(created_at, 1, 10) AS day, SUM(total_tokens) AS tokens
                FROM llm_usage_ledger WHERE created_at>=? AND created_at<? GROUP BY day
            """, window):
                if row["day"] in daily:
                    daily[row["day"]]["total_tokens"] = row["tokens"] or 0
        latencies.sort()
        return {
            "days": days, "total_runs": total, "completed_runs": completed, "failed_runs": failed,
            "error_rate": round(failed / total, 4) if total else 0.0,
            "latency_ms": {"p50": _percentile(latencies, 0.5) if latencies else None,
                           "p95": _percentile(latencies, 0.95) if latencies else None,
                           "avg": round(sum(latencies) / len(latencies), 2) if latencies else None},
            "intent_methods": dict(intents), "tool_failures": tool_failures,
            "fallback_count": sum(row["failures"] for row in stages),
            "tokens": {"prompt": sum(row["prompt"] for row in stages),
                       "completion": sum(row["completion"] for row in stages),
                       "total": sum(row["total_tokens"] for row in stages)},
            "by_stage": [{key: row[key] for key in ("stage", "calls", "failures", "avg_duration_ms", "total_tokens")} for row in stages],
            "daily": list(daily.values()),
        }

    def append_run_trace(self, run_id, step):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM runs WHERE id=? AND user_id=?", (run_id, self.user_id)).fetchone()
            if row:
                run = json.loads(row[0])
                run.setdefault("trace", []).append(step)
                db.execute("UPDATE runs SET body=? WHERE id=? AND user_id=?",
                           (json.dumps(run, ensure_ascii=False), run_id, self.user_id))

    def save_evaluation_batch(self, report):
        summary = {key: value for key, value in report.items() if key != "cases"}
        with self.connection() as db:
            db.execute("INSERT INTO evaluation_batches VALUES (?,?,?,?)",
                       (report["id"], json.dumps(summary, ensure_ascii=False),
                        json.dumps(report, ensure_ascii=False), report["created_at"]))

    def evaluation_batches(self):
        with self.connection() as db:
            return [json.loads(row[0]) for row in db.execute(
                "SELECT summary FROM evaluation_batches ORDER BY created_at DESC LIMIT 30")]

    def evaluation_batch(self, batch_id):
        with self.connection() as db:
            row = db.execute("SELECT report FROM evaluation_batches WHERE id=?", (batch_id,)).fetchone()
            return json.loads(row[0]) if row else None

    def evaluations(self):
        with self.connection() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT body FROM run_evaluations ORDER BY updated_at DESC")]

    def evaluation_source(self, run_id):
        with self.connection() as db:
            row = db.execute('SELECT body FROM runs WHERE id=?', (run_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def regression_cases(self):
        with self.connection() as db:
            return [json.loads(row[0]) for row in db.execute('SELECT body FROM regression_cases WHERE active=1 ORDER BY created_at,id')]

    def save_regression_case(self, case):
        with self.connection() as db:
            db.execute('BEGIN IMMEDIATE')
            existing = db.execute('SELECT body FROM regression_cases WHERE id=?', (case['id'],)).fetchone()
            if existing:
                db.execute('UPDATE regression_cases SET active=0 WHERE source_run_id=?', (case['source_run_id'],))
                db.execute('UPDATE regression_cases SET active=1 WHERE id=?', (case['id'],))
                return json.loads(existing[0])
            db.execute('UPDATE regression_cases SET active=0 WHERE source_run_id=?', (case['source_run_id'],))
            case = dict(case, created_at=now())
            db.execute('INSERT INTO regression_cases VALUES (?,?,?,?,?)', (case['id'], case['source_run_id'], json.dumps(case, ensure_ascii=False), 1, case['created_at']))
        return case

    def archive_regression_case(self, case_id):
        with self.connection() as db:
            cursor = db.execute('UPDATE regression_cases SET active=0 WHERE id=?', (case_id,))
            if not cursor.rowcount:
                raise KeyError(case_id)

    def save_evaluation(self, run_id, evaluator_id, body):
        with self.connection() as db:
            if not db.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone():
                raise KeyError(run_id)
            saved = dict(body, run_id=run_id, evaluator_id=evaluator_id, updated_at=now())
            db.execute(
                "INSERT OR REPLACE INTO run_evaluations VALUES (?,?,?,?)",
                (run_id, evaluator_id, json.dumps(saved, ensure_ascii=False), saved["updated_at"]),
            )
        return saved

    def _pending_draft(self, db, draft_id, sport):
        row = db.execute("SELECT body FROM plans WHERE id=? AND user_id=?", (draft_id, self.user_id)).fetchone()
        if not row:
            return None
        draft = json.loads(row[0])
        active = self._active(db, sport)
        if (draft["sport"] == sport and draft["status"] == "draft"
                and draft["base_version"] == (active["version"] if active else 0)):
            return draft
        return None

    def is_pending_draft(self, draft_id, sport):
        with self.connection() as db:
            return self._pending_draft(db, draft_id, sport) is not None

    def save_draft(self, draft, base_version, constraints, *, temporary_availability=(),
                   temporary_equipment=(), temporary_minutes=False, revision_of=None, rule_period=None,
                   selection_source=None):
        for block in draft["blocks"]:
            check_equipment(block, constraints)
        draft = dict(draft, id=str(uuid4()), version=base_version + 1, status="draft", base_version=base_version, constraints=constraints)
        # Only the server's intake may grant one-plan exceptions. Never trust proposal flags.
        for name in ("temporary_availability", "temporary_equipment", "temporary_minutes"):
            draft.pop(name, None)
        if temporary_availability:
            draft["temporary_availability"] = list(temporary_availability)
        if temporary_equipment:
            draft["temporary_equipment"] = sorted(temporary_equipment)
        if temporary_minutes:
            draft["temporary_minutes"] = True
        if rule_period in {"weekday", "weekend"}:
            draft["rule_period"] = rule_period
        with self.connection() as db:
            if revision_of or selection_source:
                db.execute("BEGIN IMMEDIATE")
            if selection_source:
                parent, mode, profile = selection_source
                self._check_selection(db, parent, draft["sport"], mode)
                if self.profile() != profile:
                    raise Conflict("生成期间档案发生变化，未保存这次草稿。")
            if revision_of:
                prior = self._pending_draft(db, revision_of, draft["sport"])
                if not prior or prior["base_version"] != base_version or not self.draft_still_safe(db, prior, self.profile()):
                    raise Conflict("待修改的草稿已经更新，请重新查看计划。")
                prior["status"] = "superseded"
                db.execute("UPDATE plans SET body=? WHERE id=? AND user_id=?",
                           (json.dumps(prior, ensure_ascii=False), revision_of, self.user_id))
                draft["revision_of"] = revision_of
            db.execute("INSERT INTO plans (id,body,base_version,created_at,user_id) VALUES (?,?,?,?,?)", (draft["id"], json.dumps(draft, ensure_ascii=False), base_version, now(),self.user_id))
        return draft

    def confirm(self, plan_id, expected_version):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body,base_version FROM plans WHERE id=? AND user_id=?", (plan_id,self.user_id)).fetchone()
            if not row:
                raise KeyError(plan_id)
            plan = json.loads(row[0])
            active = self._active(db)
            if plan["status"] == "active" and active and active["id"] == plan_id:
                if expected_version not in (row[1], plan["version"]):
                    raise Conflict("确认版本不匹配，请刷新后再试。")
                return plan
            current = active["version"] if active else 0
            if plan["status"] != "draft" or expected_version != current or row[1] != current:
                raise Conflict("计划已更新，此草稿已过期。请根据最新计划重新生成。")
            profile = self.profile()
            if profile["sport"] != plan["sport"]:
                raise Conflict("运动项目已改变，请按新档案重新生成计划。")
            if not self.draft_still_safe(db, plan, profile):
                raise Conflict("身体情况有更新，请按当前状态重新拟定。")
            limits = plan["constraints"]
            # Older drafts have no explicit one-off exceptions. Keep the original checks for them.
            ceiling = limits["available_minutes"]
            if period := plan.get("rule_period"):
                ceiling = min(ceiling, self._chat_rules(db, plan["sport"])["values"].get(period, ceiling))
            if not plan.get("temporary_minutes"):
                ceiling = min(ceiling, profile["available_minutes"])
            if sum(b["minutes"] for b in plan["blocks"]) > ceiling:
                raise Conflict("可用时间已改变，请重新生成计划。")
            try:
                for block in plan["blocks"]:
                    check_block(block, limits)
                    check_block(block, profile, temporary=plan.get("temporary_availability", ()),
                                temporary_equipment=plan.get("temporary_equipment", ()))
            except PlanLimitError as exc:
                raise Conflict("计划与本次条件或当前档案不符，请重新生成。") from exc
            if active:
                active["status"] = "superseded"
                db.execute("UPDATE plans SET body=? WHERE id=?", (json.dumps(active, ensure_ascii=False), active["id"]))
            plan["status"] = "active"
            plan["confirmed_at"] = now()
            db.execute("UPDATE plans SET body=? WHERE id=?", (json.dumps(plan, ensure_ascii=False), plan_id))
        return plan

    def record_session(self, request):
        body = request.model_dump() if hasattr(request, "model_dump") else dict(request)
        body["sport"] = body.get("sport") or self.profile()["sport"]
        sport=body["sport"]
        if sport != "fitness" and body.get("exercises"):
            raise ValueError("器械组数仅用于健身记录")
        if sport == "fitness" and (body.get("wins") is not None or body.get("shots_made") is not None or body.get("session_type")=="match"):
            raise ValueError("健身记录不包含比赛胜负")
        if sport != "basketball" and body.get("shots_made") is not None:
            raise ValueError("投篮数据仅用于篮球")
        if body.get("wins") is not None and body.get("session_type") != "match":
            raise ValueError("胜负场次请选择比赛记录")
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            return self._insert_session(db, body)

    def _insert_session(self, db, body):
        sport = body["sport"]
        canonical = json.dumps(body, ensure_ascii=False, sort_keys=True)
        existing = db.execute("SELECT request,body FROM session_keys WHERE user_id=? AND idem=?", (self.user_id,body["idempotency_key"])).fetchone()
        if existing:
            if existing[0] != canonical:
                raise Conflict("同一提交标识已用于不同记录，请重新提交。")
            return json.loads(existing[1])
        active = self._active(db,sport)
        saved = dict(body, id=str(uuid4()), created_at=now(), plan_id=active["id"] if active else None,feedback=session_feedback(body))
        db.execute("INSERT INTO sessions (id,idem,request,body,created_at,user_id) VALUES (?,?,?,?,?,?)", (saved["id"],self.user_id+":"+body["idempotency_key"],canonical,json.dumps(saved,ensure_ascii=False),saved["created_at"],self.user_id))
        db.execute("INSERT INTO session_keys VALUES (?,?,?,?)",(self.user_id,body["idempotency_key"],canonical,json.dumps(saved,ensure_ascii=False)))
        return saved

    def edit_training_proposal(self, run_id, changes):
        """Edit the pending form, never the session or an executed tool."""
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM runs WHERE id=? AND user_id=?", (run_id, self.user_id)).fetchone()
            run = json.loads(row[0]) if row else {}
            item = run.get("tool_action", {})
            if item.get("name") != "record_training_session" or item.get("status") != "pending":
                raise Conflict("没有可修改的训练记录草稿。")
            item.update({k: changes[k] for k in ("minutes", "difficulty", "notes") if k in changes})
            db.execute("UPDATE runs SET body=? WHERE id=? AND user_id=?",
                       (json.dumps(run, ensure_ascii=False), run_id, self.user_id))
            return item

    def resolve_training_tool(self, run_id, decision, values=None):
        from .models import SessionRequest
        started = time.perf_counter()

        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM runs WHERE id=? AND user_id=?", (run_id, self.user_id)).fetchone()
            if not row:
                raise KeyError(run_id)
            run = json.loads(row[0])
            action = run.get("tool_action")
            if not action or action["name"] != "record_training_session":
                raise Conflict("该对话没有待确认的训练记录。")
            if action["status"] != "pending":
                same_decision = action["status"] == ("executed" if decision == "confirm" else "cancelled")
                if same_decision and (decision == "cancel" or action.get("confirmed_values") == values):
                    return run
                raise Conflict("该操作已处理，请刷新查看结果。")
            prior_answer = run.pop("other_results", None)
            # A chat reply has its own receipt. Keep the original preview for the
            # transcript while legacy clients and button users read the final answer.
            if prior_answer is not None:
                run["proposal_answer"] = run.get("answer", "")
            if decision == "confirm":
                # Only include structured measurements from the owner's visible pending proposal.
                request = SessionRequest.model_validate({**action.get("details", {}), **values, "sport": run["sport"],
                                                         "idempotency_key": f"chat-tool-{run_id}"})
                saved = self._insert_session(db, request.model_dump())
                action.update(status="executed", session_id=saved["id"], confirmed_values=values)
                run.update(status="completed", answer=f"训练已记录，共 {saved['minutes']} 分钟，主观难度 {saved['difficulty']}/10。")
                node, summary = "tool_execute", "通过 MCP 保存已确认的训练记录"
                output = {"tool": action["name"], "session_id": saved["id"]}
            else:
                action["status"] = "cancelled"
                run.update(status="cancelled", answer="已取消这次训练记录。")
                node, summary = "tool_cancel", "用户取消待执行工具"
                output = {"tool": action["name"]}
            if prior_answer:
                run["answer"] = prior_answer + "\n\n" + run["answer"]
            for task in run.get("tasks", []):
                if task["kind"] == "record":
                    task["status"] = "confirmed" if decision == "confirm" else "cancelled"
            pending = next((step for step in run["trace"] if step["node"] == "tool_interrupt"), {})
            run["trace"].append(trace(node, started, summary, parent_span_id=pending.get("span_id"),
                                      status="cancelled" if decision == "cancel" else "ok",
                                      input={"tool": action["name"], "arguments": values} if values else None,
                                      output=output))
            db.execute("UPDATE runs SET body=? WHERE id=? AND user_id=?", (json.dumps(run, ensure_ascii=False), run_id, self.user_id))
            return run

    def equipment(self):
        with self.connection() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT body FROM equipment WHERE user_id=? ORDER BY created_at DESC",(self.user_id,))]

    def save_equipment(self, body, image=None):
        saved=dict(body,id=str(uuid4()),created_at=now())
        with self.connection() as db:
            if image is not None:
                image_id = str(uuid4())
                saved["image_url"] = f"/api/equipment-images/{image_id}"
                db.execute("INSERT INTO equipment_images VALUES (?,?,?,?,?)", (image_id,self.user_id,image[0],image[1],saved["created_at"]))
            db.execute("INSERT INTO equipment VALUES (?,?,?,?)",(saved["id"],self.user_id,json.dumps(saved,ensure_ascii=False),saved["created_at"]))
        return saved

    def equipment_image(self, image_id):
        with self.connection() as db:
            row = db.execute("SELECT content,media_type FROM equipment_images WHERE id=? AND user_id=?", (image_id,self.user_id)).fetchone()
        return (row["content"],row["media_type"]) if row else None

    def delete_equipment(self, item_id):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT body FROM equipment WHERE id=? AND user_id=?", (item_id,self.user_id)).fetchone()
            if not row:
                raise KeyError(item_id)
            db.execute("DELETE FROM equipment WHERE id=? AND user_id=?",(item_id,self.user_id))
            url = json.loads(row["body"]).get("image_url", "")
            if url.startswith("/api/equipment-images/"):
                db.execute("DELETE FROM equipment_images WHERE id=? AND user_id=?", (url.rsplit("/",1)[-1],self.user_id))

    def growth(self, sport=None):
        sport = sport or self.profile()["sport"]
        with self.connection() as db:
            records=[json.loads(r[0]) for r in db.execute("SELECT body FROM sessions WHERE user_id=? ORDER BY created_at,rowid",(self.user_id,))]
        records=[r for r in records if r["sport"]==sport]
        execution=[];strength={};matches=[]
        for r in records:
            score=r.get("feedback",{}).get("score")
            if score is not None:
                execution.append({"date":r["created_at"],"session_id":r["id"],"score":score})
            for exercise in r.get("exercises",[]):
                sets=[s for s in exercise["sets"] if not s.get("warmup")]
                if sets:
                    best=max(sets,key=lambda s:(s["weight_kg"],s["reps"]))
                    strength.setdefault(exercise["name"],[]).append({"date":r["created_at"],"session_id":r["id"],"weight_kg":best["weight_kg"],"reps":best["reps"]})
            if r.get("wins") is not None:
                matches.append({"date":r["created_at"],"wins":r["wins"],"losses":r["losses"]})
        return {"sport":sport,"execution":execution,"strength":[{"name":k,"points":v} for k,v in strength.items()],"matches":matches,"summary":f"当前专项有 {len(records)} 次真实记录。曲线展示记录变化，不代表专业能力评级或真实1RM。"}

    def state(self, *, runs=None):
        return {"profile":self.profile(),"active_plan":self.active_plan(),"sessions":self.sessions(),"runs":self.runs() if runs is None else runs,"equipment":self.equipment(),"growth":self.growth()}

    def users(self):
        with self.connection() as db:
            return [dict(r) for r in db.execute("SELECT id,username,role,created_at,(SELECT COUNT(*) FROM sessions WHERE user_id=users.id) session_count,(SELECT COUNT(*) FROM runs WHERE user_id=users.id) run_count FROM users ORDER BY created_at")]

    def has_users(self):
        with self.connection() as db:
            return bool(db.execute("SELECT 1 FROM users LIMIT 1").fetchone())

    def invites(self):
        with self.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM invite_codes ORDER BY created_at DESC, rowid DESC")]

    def create_invite(self, label, max_uses, expires_days, created_by):
        expires_at = None if expires_days is None else time.time() + expires_days * 86400
        alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
        with self.connection() as db:
            while True:
                code = "".join(secrets.choice(alphabet) for _ in range(12))
                cursor = db.execute("""
                    INSERT INTO invite_codes (code, label, max_uses, created_by, created_at, expires_at)
                    VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(code) DO NOTHING
                """, (code, label, max_uses, created_by, now(), expires_at))
                if cursor.rowcount:
                    return dict(db.execute("SELECT * FROM invite_codes WHERE code=?", (code,)).fetchone())

    def revoke_invite(self, code):
        with self.connection() as db:
            return bool(db.execute("UPDATE invite_codes SET revoked=1 WHERE code=?", (code,)).rowcount)

    def allow_auth(self, key, limit):
        bucket = hashlib.sha256(key.encode()).hexdigest()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute("DELETE FROM auth_window WHERE at<=?", (now - 60,))
            if db.execute("SELECT count(*) FROM auth_window WHERE bucket=?", (bucket,)).fetchone()[0] >= limit:
                return False
            db.execute("INSERT INTO auth_window VALUES (?,?)", (bucket, now))
            return True

    def model_budget(self, member_cap, site_cap, *, reserve):
        """A provider attempt consumes both budgets or neither, including retries."""
        with self.connection() as db:
            if reserve:
                db.execute("BEGIN IMMEDIATE")
            day = datetime.now(timezone.utc).date().isoformat()
            buckets = {"site": site_cap, "user/" + self.user_id: member_cap}
            for bucket, cap in buckets.items():
                row = db.execute("SELECT used FROM model_requests WHERE utc_day=? AND bucket=?",
                                 (day, bucket)).fetchone()
                if row and row[0] >= cap:
                    return False
            if reserve:
                db.executemany("""INSERT INTO model_requests VALUES (?,?,1)
                    ON CONFLICT(utc_day,bucket) DO UPDATE SET used=used+1""", [(day, b) for b in buckets])
            return True

    def reserve_daily_chat(self, limit):
        utc_day = datetime.now(timezone.utc).date().isoformat()
        with self.connection() as db:
            return bool(db.execute("""
                INSERT INTO daily_chat_usage VALUES (?, ?, 1)
                ON CONFLICT(user_id, utc_day) DO UPDATE SET used_count=used_count+1
                WHERE ?=0 OR used_count < ?
            """, (self.user_id, utc_day, limit, limit)).rowcount)

    def register(self, username, password, *, invite_code="", invite_only=False, static_invite=""):
        salt=secrets.token_hex(16)
        digest=hashlib.pbkdf2_hmac("sha256",password.encode(),bytes.fromhex(salt),300000).hex()
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            first=not db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
            if not first and (invite_only or static_invite):
                cleaned = invite_code.strip()
                if not cleaned:
                    raise InvalidInvite("需要有效的邀请码才能注册")
                if not (static_invite and hmac.compare_digest(cleaned.encode(), static_invite.strip().encode())):
                    used = db.execute("""
                        UPDATE invite_codes SET used_count=used_count+1
                        WHERE code=? AND revoked=0 AND used_count < max_uses
                          AND (expires_at IS NULL OR expires_at > ?)
                    """, (cleaned.upper(), time.time()))
                    if not used.rowcount:
                        raise InvalidInvite("邀请码无效、已过期或已用完")
            user={"id":str(uuid4()),"username":username,"role":"admin" if first else "member"}
            try:
                db.execute("INSERT INTO users VALUES (?,?,?,?,?,?,?)",(user["id"],username,digest,salt,user["role"],"fitness",now()))
            except sqlite3.IntegrityError:
                raise Conflict("该用户名已被使用")
            if first:
                legacy=json.loads(db.execute("SELECT body FROM profile WHERE id=1").fetchone()[0])
                for table in ("plans","sessions","runs","llm_usage_ledger"):
                    db.execute(f"UPDATE {table} SET user_id=? WHERE user_id='legacy'",(user["id"],))
                db.execute("UPDATE sport_profiles SET user_id=? WHERE user_id='legacy'",(user["id"],))
                db.execute("UPDATE chat_rules SET user_id=? WHERE user_id='legacy'",(user["id"],))
                # The legacy local profile is adopted, rather than silently replacing user data.
                db.execute("UPDATE users SET selected_sport=? WHERE id=?",(legacy["sport"],user["id"]))
                for r in db.execute("SELECT request,body FROM sessions WHERE user_id=?",(user["id"],)).fetchall():
                    payload=json.loads(r[0])
                    db.execute("INSERT OR IGNORE INTO session_keys VALUES (?,?,?,?)",(user["id"],payload["idempotency_key"],r[0],r[1]))
        return user

    def authenticate(self, username, password):
        with self.connection() as db:
            row=db.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE",(username,)).fetchone()
        salt=bytes.fromhex(row["salt"]) if row else b"missing-user-salt"
        digest=hashlib.pbkdf2_hmac("sha256",password.encode(),salt,300000).hex()
        if not row or not hmac.compare_digest(digest,row["password_hash"]):
            return None
        return {k:row[k] for k in ("id","username","role")}

    def issue_session(self,user_id):
        token=secrets.token_urlsafe(32)
        with self.connection() as db:
            db.execute("DELETE FROM auth_sessions WHERE expires<?",(time.time(),))
            db.execute("INSERT INTO auth_sessions VALUES (?,?,?)",(hashlib.sha256(token.encode()).hexdigest(),user_id,time.time()+7*86400))
        return token

    def session_user(self,token):
        if not token:
            return None
        with self.connection() as db:
            row=db.execute("SELECT u.id,u.username,u.role FROM users u JOIN auth_sessions a ON a.user_id=u.id WHERE a.token_hash=? AND a.expires>?",(hashlib.sha256(token.encode()).hexdigest(),time.time())).fetchone()
        return dict(row) if row else None

    def logout(self,token):
        if token:
            with self.connection() as db:
                db.execute("DELETE FROM auth_sessions WHERE token_hash=?",(hashlib.sha256(token.encode()).hexdigest(),))

    def create_mobile_pairing(self):
        code = secrets.token_hex(8).upper()
        with self.connection() as db:
            db.execute("DELETE FROM mobile_pairings WHERE user_id=? OR expires<?", (self.user_id, time.time()))
            db.execute("INSERT INTO mobile_pairings VALUES (?,?,?)", (hashlib.sha256(code.encode()).hexdigest(), self.user_id, time.time()+300))
        return {"code": code, "expires_in": 300}

    def exchange_mobile_pairing(self, code):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT user_id FROM mobile_pairings WHERE code_hash=? AND expires>?", (hashlib.sha256(code.upper().encode()).hexdigest(), time.time())).fetchone()
            if not row:
                return None
            db.execute("DELETE FROM mobile_pairings WHERE code_hash=?", (hashlib.sha256(code.upper().encode()).hexdigest(),))
            token = self._issue_mobile_session(db, row[0])
        return {"token": token, "expires_in": 86400, "user": self.mobile_session_user(token)}

    def _issue_mobile_session(self, db, user_id):
        token = secrets.token_urlsafe(32)
        db.execute("DELETE FROM mobile_sessions WHERE expires<?", (time.time(),))
        db.execute("INSERT INTO mobile_sessions VALUES (?,?,?)", (hashlib.sha256(token.encode()).hexdigest(), user_id, time.time()+86400))
        return token

    def issue_mobile_session(self, user_id):
        with self.connection() as db:
            token = self._issue_mobile_session(db, user_id)
        return {"token": token, "expires_in": 86400, "user": self.mobile_session_user(token)}

    def mobile_session_user(self, token):
        if not token:
            return None
        with self.connection() as db:
            row = db.execute("SELECT u.id,u.username,u.role FROM users u JOIN mobile_sessions s ON s.user_id=u.id WHERE s.token_hash=? AND s.expires>?", (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
        return dict(row) if row else None

    def logout_mobile(self, token):
        if token:
            with self.connection() as db:
                db.execute("DELETE FROM mobile_sessions WHERE token_hash=?", (hashlib.sha256(token.encode()).hexdigest(),))

    def revoke_mobile_sessions(self):
        with self.connection() as db:
            db.execute("DELETE FROM mobile_sessions WHERE user_id=?", (self.user_id,))
            db.execute("DELETE FROM mobile_pairings WHERE user_id=?", (self.user_id,))


def session_feedback(body):
    completion=body.get("completion_percent")
    score=max(1,completion) if completion is not None else None
    recommendations=[]
    if body.get("pain","none") != "none":
        recommendations.append("已记录身体不适，本次不自动增加训练负荷；下次先确认身体情况和可执行内容。")
    if completion is not None and completion<80:
        recommendations.append("下次缩小目标或减少内容，优先使用能持续完成的安排。")
    if not recommendations:
        recommendations.append("保持可比较的动作和记录口径，再观察多次变化。")
    return {"score":score,"label":"训练执行评分","version":"completion-v1","breakdown":[{"name":"自填计划完成度","value":completion,"weight":1.0}],"summary":"评分仅映射自填完成度（0%显示1分），不评价真实能力，不按重量、胜负或吃力程度加分。" if score is not None else "未填写完成度，暂不足以评分。","recommendations":recommendations}
