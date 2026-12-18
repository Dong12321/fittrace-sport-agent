"""Explicit live API acceptance check in an isolated temporary user database."""
import json
import os
import secrets
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/"backend"))
from fastapi.testclient import TestClient
from app.main import app, _auth_attempts


def main():
    previous=os.environ.get("SPORT_AGENT_DB")
    report={"created_at":datetime.now(timezone.utc).isoformat(),"provider":"bailian","checks":{},"runs":[]}
    try:
        with tempfile.TemporaryDirectory(prefix="courtwise-bailian-check-") as folder:
            os.environ["SPORT_AGENT_DB"]=str(Path(folder)/"state.sqlite3")
            _auth_attempts.clear()
            with TestClient(app) as client:
                auth=client.post("/api/auth/register",json={"username":"live-check","password":secrets.token_urlsafe(24)})
                auth.raise_for_status()
                profile=client.get("/api/state").json()["profile"]
                client.put("/api/profile",json={**profile,"sport":"fitness","equipment":"哑铃、平板训练凳","has_court":True,"available_minutes":30}).raise_for_status()
                question=client.post("/api/chat",json={"message":"我想学习卧推：讲清起始姿势、动作过程和两个常见错误，附资料引用，不需要训练计划。","provider":"bailian"})
                report["checks"]["learning_http"]=question.status_code==200
                report["runs"].append(question.json())
                if question.status_code!=200:
                    return report
                report["checks"]["learning_evidence"]=bool(question.json()["evidence"])
                report["checks"]["learning_intent"]=question.json()["intent"]=="sport_qa"
                report["checks"]["learning_not_plan"]=question.json()["draft_plan"] is None
                record=client.post("/api/sessions",json={"idempotency_key":"live-training-feedback","minutes":20,"difficulty":7,"completion_percent":75,"pain":"none","notes":"最后一组没有完成，下次希望减少内容。","exercises":[{"name":"哑铃卧推","sets":[{"weight_kg":10,"reps":8},{"weight_kg":10,"reps":6}]}]})
                report["checks"]["record_saved"]=record.status_code==200
                review=client.post("/api/chat",json={"message":"复盘我最近一次训练的实际完成情况，并说明下次怎么调整；这次先不生成计划。","provider":"bailian"})
                report["checks"]["review_http"]=review.status_code==200
                report["runs"].append(review.json())
                plan=client.post("/api/chat",json={"message":"我目前没有不适，在健身房有哑铃和训练凳，没有搭档，已学会基础动作。结合上次未完成的反馈，安排20分钟低难度训练计划，休息和准备结束都计入总时长。","provider":"bailian"})
                report["checks"]["plan_http"]=plan.status_code==200
                report["runs"].append(plan.json())
                draft=plan.json().get("draft_plan")
                report["checks"]["plan_present"]=bool(draft)
                if draft:
                    report["checks"]["plan_budget"]=sum(b["minutes"] for b in draft["blocks"])==draft["total_minutes"]<=20
                    report["checks"]["partner_constraint"]=not any(b["requires_partner"] for b in draft["blocks"])
                    report["checks"]["not_auto_confirmed"]=client.get("/api/state").json()["active_plan"] is None
                    report["checks"]["confirmation"]=client.post(f"/api/plans/{draft['id']}/confirm",json={"expected_version":0}).status_code==200
                report["admin_runs"]=client.get("/api/admin/runs").json()
        return report
    finally:
        if previous is None:os.environ.pop("SPORT_AGENT_DB",None)
        else:os.environ["SPORT_AGENT_DB"]=previous
        report["passed"]=bool(report["checks"]) and all(report["checks"].values()) and "plan_present" in report["checks"]
        target=ROOT/"reports"/"bailian-live-v2.json"
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")


if __name__=="__main__":
    result=main()
    print(json.dumps({"passed":result["passed"],"checks":result["checks"],"models":[r.get("model") for r in result["runs"]]},ensure_ascii=False))
    raise SystemExit(0 if result["passed"] else 1)
