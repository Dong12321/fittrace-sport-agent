"""The original-plan prompts must ask for missing facts before drafting."""
import asyncio
import json

import pytest

from backend.app.agent import run_chat
from backend.app.models import SessionRequest
from backend.app.store import Store
from project_paths import CASES

QUESTIONS = json.loads((CASES / "agent_eval.json").read_bytes())["cases"]
SUPPLEMENTS = json.loads((CASES / "plan_profiles.json").read_bytes())["profiles"]


@pytest.mark.parametrize("case", [c for c in QUESTIONS if c["id"] in SUPPLEMENTS], ids=lambda c: c["id"])
def test_missing_profile_fields_block_the_plan(tmp_path, case):
    db = Store(tmp_path / "state.sqlite3")
    original = db.save_profile({**db.profile(), **case.get("profile", {})})
    for i, session in enumerate(case.get("sessions", [])):
        db.record_session(SessionRequest(idempotency_key=f"seed-{i:04d}", **session))
    count = len(db.sessions())
    run = asyncio.run(run_chat(db, case["question"], "demo", live_external=False))
    assert run["status"] == "waiting_information"
    assert run["intent"] == case["expected_intent"]
    assert set(run["workflow"]["missing"]) == set(SUPPLEMENTS[case["id"]])
    assert not run["draft_plan"] and db.active_plan() is None
    assert len(db.sessions()) == count and db.profile() == original
    assert not run.get("tool_results")
