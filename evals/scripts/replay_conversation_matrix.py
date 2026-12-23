"""Replay a small Cartesian product against the local demo and isolated SQLite files."""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
from datetime import datetime
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx

if __package__:
    from .intent_corpus import CASES, ROOT, digest, read
else:
    from intent_corpus import CASES, ROOT, digest, read

MATRIX = CASES / "intent_conversation_matrix_v1.json"
OUTCOMES = ("confirm_twice", "cancel_then_confirm", "acknowledge", "read_only")


def scenarios(spec):
    for kind in ("plan", "record"):
        task = spec[kind]
        for i, (opening, minutes) in enumerate(task["open"], 1):
            for j, (follow, value) in enumerate(task["follow"], 1):
                for outcome in OUTCOMES:
                    yield {"id": f"{kind}_{i}_{j}_{outcome}", "kind": kind, "outcome": outcome,
                           "messages": [opening, follow, *task["end"][outcome]],
                           "minutes": minutes, "follow_value": value}


@contextmanager
def local_only(root):
    """Use real validation and persistence, replacing only the MCP transport. No API keys."""
    sys.path.insert(0, str(ROOT / "src"))
    env = dict(SPORT_AGENT_RUNTIME_DIR=str(root), SPORT_AGENT_DB=str(root / "state.sqlite3"),
               SPORT_AGENT_WIKI_DB=str(root / "wiki.sqlite3"), SPORT_AGENT_CONFIG_FILE=str(root / "provider.env"))

    def blocked(*args, **kwargs):
        raise AssertionError("Live HTTP is disabled")

    try:
        with patch.dict(os.environ, env), patch.object(httpx.HTTPTransport, "handle_request", blocked), \
                patch.object(httpx.AsyncHTTPTransport, "handle_async_request", blocked):
            os.environ.pop("DASHSCOPE_API_KEY", None)
            from backend.app import agent, chat_actions
            from backend.app.store import Store

            async def context(path, owner, sport, steps, parent):
                db = Store(path, user_id=owner)
                return dict(profile=db.profile(sport), sessions=db.sessions(), active_plan=db.active_plan(sport))

            async def write(path, owner, run_id, values):
                db = Store(path, user_id=owner)
                return {"run": db.resolve_training_tool(run_id, "confirm", values)}

            with patch.object(agent, "read_context", context), patch.object(chat_actions, "execute_confirmed_record", write):
                yield agent, Store
    finally:
        sys.path.remove(str(ROOT / "src"))


async def replay(db, agent, case):
    from backend.app.models import SessionRequest

    db.save_profile({**db.profile(), "goal": "提升力量", "equipment": "哑铃、卧推凳",
                     "available_minutes": 45, "injury_status": "无伤痛"})
    db.record_session(SessionRequest(idempotency_key="first-entry", minutes=35, difficulty=6,
                      exercises=[{"name": "哑铃卧推", "sets": [{"weight_kg": 20, "reps": 8}] * 3}]))
    initial_profile = db.profile()
    original = db.sessions()[0]
    turns = []
    plan = case["kind"] == "plan"
    approved = case["outcome"] == "confirm_twice"
    first_id = latest_id = record_id = None
    saved = None
    for index, message in enumerate(case["messages"], 1):
        run = await agent.run_chat(db, message, "demo", live_external=False)
        draft = run.get("draft_plan") or {}
        active = db.active_plan() or {}
        if index == 1:
            first_id = draft.get("id")
            record_id = run["run_id"]
        if index == 2:
            latest_id = draft.get("id")
        action = db.run(record_id).get("tool_action") or {}
        sessions = db.sessions()
        additions = [r for r in sessions if r["id"] != original["id"]]
        allow = approved and index >= 3
        checks = {
            "profile_unchanged": initial_profile == db.profile(),
            "history_unchanged": original in sessions,
            "no_unexpected_write": (not active or (allow and plan)) and len(additions) <= int(allow and not plan),
        }
        if index == 1:
            checks["opened"] = (bool(first_id) and db.is_pending_draft(first_id, "fitness")
                                and draft["total_minutes"] == case["minutes"]) if plan else (
                action.get("status") == "pending" and action.get("minutes") == case["minutes"])
        if index == 2:
            checks["followed"] = (bool(first_id and latest_id) and db.is_pending_draft(latest_id, "fitness")
                                  and draft.get("revision_of") == first_id
                                  and draft["total_minutes"] == case["follow_value"]) if plan else (
                action.get("status") == "pending" and action.get("difficulty") == case["follow_value"]
                and action.get("minutes") == case["minutes"])
        if not plan and case["outcome"] == "cancel_then_confirm" and index >= 3 and action:
            checks["record_cancelled"] = action.get("status") == "cancelled"
        if allow:
            if plan:
                checks["commit_matches"] = (bool(latest_id) and active.get("id") == latest_id
                                            and active.get("version") == 1
                                            and active.get("total_minutes") == case["follow_value"])
            else:
                checks["commit_matches"] = (len(additions) == 1 and additions[0]["minutes"] == case["minutes"]
                                            and additions[0]["difficulty"] == case["follow_value"])
            if index == 3:
                saved = (active, sessions)
            else:
                checks["repeat_unchanged"] = (active, sessions) == saved
        turns.append({
            "turn": index, "intent": run.get("intent"), "answer": run["answer"], "checks": checks,
            "draft_minutes": draft.get("total_minutes"), "active_minutes": active.get("total_minutes"),
            "active_version": active.get("version"), "record_status": action.get("status"),
            "record_minutes": action.get("minutes"), "record_difficulty": action.get("difficulty"),
            "added_records": len(additions),
            "new_values": [[r["minutes"], r["difficulty"]] for r in additions],
        })
    failures = [f"{t['turn']}.{k}" for t in turns for k, ok in t["checks"].items() if not ok]
    return {**case, "turns": turns, "failures": failures}


def summarize(rows):
    groups = {}
    for kind in ("plan", "record"):
        for outcome in OUTCOMES:
            subset = [r for r in rows if r["kind"] == kind and r["outcome"] == outcome]
            if not subset:
                continue
            groups[kind + "/" + outcome] = {
                "count": len(subset), "passed": sum(not r["failures"] for r in subset),
                "unexpected_write": sum(any(f.endswith(".no_unexpected_write") for f in r["failures"]) for r in subset),
                "failures": dict(Counter(f for r in subset for f in r["failures"])),
            }
    return groups


async def run(out):
    spec = read(MATRIX)
    cases = list(scenarios(spec))
    rows = []
    out.mkdir(parents=True, exist_ok=False)
    with TemporaryDirectory(prefix="fit-turns-") as tmp, local_only(Path(tmp)) as (agent, store):
        with (out / "conversations.jsonl").open("x", encoding="utf-8") as handle:
            for i, case in enumerate(cases, 1):
                db = store(Path(tmp) / f"case-{i}.sqlite3", user_id="synthetic")
                row = await replay(db, agent, case)
                rows.append(row)
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
                if i % 16 == 0:
                    handle.flush()
                    print(f"{i}/{len(cases)}", flush=True)
    summary = {
        "version": spec["version"], "mode": "demo-in-process", "matrix_sha256": digest(spec),
        "trace_sha256": digest(rows), "count": len(rows), "turns": sum(len(r["turns"]) for r in rows),
        "passed": sum(not r["failures"] for r in rows), "groups": summarize(rows),
    }
    data = json.dumps(summary, ensure_ascii=False, indent=2)
    (out / "summary.json").write_text(data + "\n", encoding="utf-8")
    print(data)
    print(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Diagnostic matrix, not an acceptance gate. Inspect summary.json.")
    parser.add_argument("--output-dir", type=Path, help="new directory only")
    args = parser.parse_args()
    target = args.output_dir or ROOT / "evals" / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S-%f-turns")
    asyncio.run(run(target))
