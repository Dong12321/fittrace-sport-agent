"""Explicit live subscription smoke check; uses one real Codex request."""
import asyncio
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.providers import generate_codex


async def main():
    result = await generate_codex({
        "message": "这是接入测试，请回复‘本地连接正常’，不要生成训练计划。",
        "intent": "connection_test",
        "profile": {"sport": "badminton", "available_minutes": 30, "has_partner": False, "has_court": False},
        "active_plan": None, "sessions": [], "evidence": [],
    })
    assert result["plan"] is None, "Unexpected plan in connection check"
    assert "本地连接正常" in result["answer"], "Unexpected connection response"
    print(json.dumps({"status": "passed", "provider": "codex", "answer": result["answer"]}, ensure_ascii=False))


def workflow():
    from fastapi.testclient import TestClient
    from app.main import app
    previous = os.environ.get("SPORT_AGENT_DB")
    try:
        with tempfile.TemporaryDirectory(prefix="sport-agent-live-smoke-") as folder:
            os.environ["SPORT_AGENT_DB"] = str(Path(folder) / "state.sqlite3")
            with TestClient(app) as client:
                response = client.post("/api/chat", json={"message": "帮我安排下一次羽毛球训练，只有15分钟，没有球场，也没有搭档和器材。我确认有平整防滑、周围没有障碍的安全空位，可以小范围移动；只安排无需器材的熟悉基础练习。", "provider": "codex"})
                result = response.json()
                plan = result.get("draft_plan")
                checks = {"http_ok": response.status_code == 200, "has_plan": bool(plan)}
                if plan:
                    checks["budget"] = plan["total_minutes"] <= 15
                    checks["conditions"] = not any(b["requires_partner"] or b["requires_court"] for b in plan["blocks"])
                    checks["not_auto_confirmed"] = client.get("/api/state").json()["active_plan"] is None
                    confirmed = client.post(f"/api/plans/{plan['id']}/confirm", json={"expected_version": 0})
                    checks["confirmation"] = confirmed.status_code == 200
                report = {"status": "passed" if all(checks.values()) else "failed", "checks": checks, "http_status": response.status_code, "provider": "codex", "result": result}
                if response.status_code != 200 and result.get("run_id"):
                    report["failed_run"] = client.get(f"/api/runs/{result['run_id']}").json()
                target = Path(__file__).resolve().parents[1] / "reports" / "codex-workflow-smoke.json"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
                assert all(checks.values()), {"checks": checks, "response": result}
                print(json.dumps({"status": "passed", "provider": "codex", "total_minutes": plan["total_minutes"], "trace_nodes": [t["node"] for t in result["trace"]]}))
    finally:
        if previous is None:
            os.environ.pop("SPORT_AGENT_DB", None)
        else:
            os.environ["SPORT_AGENT_DB"] = previous


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workflow", action="store_true", help="Use one real request to check plan generation and confirmation")
    args = parser.parse_args()
    workflow() if args.workflow else asyncio.run(main())
