"""Replay the management evaluation suite without changing real user data."""
import argparse
import asyncio
import os
import tempfile
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from project_paths import RUNS
from backend.app.evaluation import BatchRequest, run_batch


async def evaluate(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    success = True
    for mode in ("rag", "wiki"):
        report = await run_batch(BatchRequest(provider="demo", knowledge_mode=mode, suite="baseline"))
        success &= report["passed_count"] == report["case_count"] > 0
        path = output_dir / f"workflow-acceptance-{mode}.json"
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps({"mode": mode, "passed": report["passed_count"], "total": report["case_count"],
                          "failures": [{"id": c["id"], "checks": [x["key"] for x in c["checks"] if not x["passed"]]}
                                       for c in report["cases"] if not c["passed"]]}, ensure_ascii=False))
    return 0 if success else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=RUNS)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="xunlian-workflow-") as tmp:
        os.environ["SPORT_AGENT_RUNTIME_DIR"] = tmp
        os.environ["SPORT_AGENT_WIKI_DB"] = str(Path(tmp) / "wiki.sqlite3")
        os.environ["SPORT_AGENT_DB"] = str(Path(tmp) / "state.sqlite3")
        raise SystemExit(asyncio.run(evaluate(args.output_dir)))
