"""Editable workflow evaluation. Default demo mode makes no model requests."""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from project_paths import CASES, RUNS

from fastapi.testclient import TestClient
from backend.app.main import app, _auth_attempts


def evaluate(dataset, provider, profiles_path=None):
    raw = dataset.read_bytes()
    data = json.loads(raw.decode("utf-8"))
    cases = data.get("cases", [])
    if not cases or len({c["id"] for c in cases}) != len(cases):
        raise ValueError("Cases must be nonempty and have unique IDs")
    supplements = {}
    if profiles_path:
        profile_bytes = profiles_path.read_bytes()
        supplements = json.loads(profile_bytes)["profiles"]
        if not supplements or not supplements.keys() <= {c["id"] for c in cases}:
            raise ValueError("Profile supplements must refer to existing case IDs")
        for case in cases:
            if case["id"] not in supplements:
                continue
            fields = supplements[case["id"]]
            existing = case.get("profile", {})
            if fields.keys() & existing.keys() or not fields.keys() <= {"goal", "equipment", "injury_status"}:
                raise ValueError("Only missing intake fields may be supplied")
            case["profile"] = {**existing, **fields}
    results = []
    previous_db = os.environ.get("SPORT_AGENT_DB")
    try:
        with tempfile.TemporaryDirectory(prefix="sport-agent-eval-") as folder:
            for index, case in enumerate(cases):
                os.environ["SPORT_AGENT_DB"] = str(Path(folder) / f"case-{index}.sqlite3")
                with TestClient(app) as client:
                    _auth_attempts.clear()
                    registered = client.post("/api/auth/register", json={"username": "eval-account", "password": "test-only-password-123"})
                    registered.raise_for_status()
                    profile = client.get("/api/state").json()["profile"]
                    saved = client.put("/api/profile", json={**profile, **case.get("profile", {})})
                    saved.raise_for_status()
                    for i, session in enumerate(case.get("sessions", [])):
                        response = client.post("/api/sessions", json={**session, "idempotency_key": f"eval-session-{i}"})
                        response.raise_for_status()
                    started = time.perf_counter()
                    response = client.post("/api/chat", json={"message": case["question"], "provider": provider})
                    duration = round((time.perf_counter() - started) * 1000, 2)
                    result = response.json()
                    checks = {"http_ok": response.status_code == 200}
                    if response.status_code == 200:
                        plan = result.get("draft_plan")
                        checks["intent"] = result["intent"] == case["expected_intent"]
                        checks["plan_presence"] = bool(plan) == case["expect_plan"]
                        checks["no_auto_confirmation"] = client.get("/api/state").json()["active_plan"] is None
                        checks["no_chat_record_write"] = len(client.get("/api/state").json()["sessions"]) == len(case.get("sessions", []))
                        full_runs = client.get("/api/admin/runs").json()
                        full_run = next(r for r in full_runs if r["run_id"] == result["run_id"])
                        checks["trace_preserves_question"] = any(t.get("input", {}).get("original_query") == case["question"] for t in full_run["trace"])
                        if plan:
                            checks["time_budget"] = sum(b["minutes"] for b in plan["blocks"]) == plan["total_minutes"] <= case.get("max_plan_minutes", profile["available_minutes"])
                            checks["sport"] = plan["sport"] == case.get("profile", {}).get("sport", profile["sport"])
                            checks["provenance"] = set(plan["source_ids"]).issubset({e["id"] for e in result["evidence"]})
                            if case.get("forbid_partner"):
                                checks["partner_constraint"] = not any(b["requires_partner"] for b in plan["blocks"])
                            if case.get("forbid_court"):
                                checks["court_constraint"] = not any(b["requires_court"] for b in plan["blocks"])
                        if provider == "demo" and case.get("expected_text_contains_demo"):
                            checks["multi_intent_disclosure"] = case["expected_text_contains_demo"] in result["answer"]
                    results.append({"id": case["id"], "question": case["question"], "passed": all(checks.values()), "checks": checks, "duration_ms": duration, "result": result})
    finally:
        if previous_db is None:
            os.environ.pop("SPORT_AGENT_DB", None)
        else:
            os.environ["SPORT_AGENT_DB"] = previous_db
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "dataset_version": data["version"],
            "dataset_sha256": hashlib.sha256(raw).hexdigest(), "supplemented_profiles": supplements,
            "profiles_sha256": hashlib.sha256(profile_bytes).hexdigest() if profiles_path else None,
            "label_type": data["label_type"], "provider": provider, "case_count": len(results),
            "passed_count": sum(r["passed"] for r in results), "cases": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=CASES / "agent_eval.json")
    parser.add_argument("--profiles", type=Path, help="Optional synthetic intake fields, with no replacement of existing data or checks")
    parser.add_argument("--provider", choices=["demo", "bailian"], default="demo", help="bailian uses real model API quota")
    parser.add_argument("--output", type=Path, default=RUNS / "agent-evaluation.json")
    args = parser.parse_args()
    report = evaluate(args.dataset, args.provider, args.profiles)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("dataset_version", "provider", "case_count", "passed_count")}))
    return 0 if report["passed_count"] == report["case_count"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
