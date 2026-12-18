"""Replay the management evaluation suite without changing real user data."""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "backend")]
from app.evaluation import BatchRequest, run_batch


async def main():
    for mode in ("rag", "wiki"):
        report = await run_batch(BatchRequest(provider="demo", knowledge_mode=mode))
        path = ROOT / "reports" / f"workflow-acceptance-{mode}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"mode": mode, "passed": report["passed_count"], "total": report["case_count"],
                          "failures": [{"id": c["id"], "checks": [x["key"] for x in c["checks"] if not x["passed"]]}
                                       for c in report["cases"] if not c["passed"]]}, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
