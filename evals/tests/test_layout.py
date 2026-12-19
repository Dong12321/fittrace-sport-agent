"""A move must not redirect runtime data, lose a test corpus or break Windows launchers."""
import json
import re
from pathlib import Path

from backend.app.evaluation import DATASET, dataset
from backend.app.intent import EXAMPLES_PATH
from backend.app.providers import SCHEMA_PATH
from backend.app.store import Store
from project_paths import CASES, DATA, REPORTS, ROOT, RUNS, SRC, runtime_dir
from rag.evaluate import DEFAULT_DATASET
from rag.retrieval import DATA_PATH
from wiki import SEED


def test_default_and_overridden_runtime_locations(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORT_AGENT_RUNTIME_DIR")
    assert runtime_dir() == ROOT / "runtime"
    assert runtime_dir().parent != SRC
    monkeypatch.delenv("SPORT_AGENT_DB")
    monkeypatch.setenv("SPORT_AGENT_RUNTIME_DIR", str(tmp_path))
    assert Store().path == tmp_path.resolve() / "state.sqlite3"


def test_source_assets_and_replay_data_are_distinct():
    assert DATA_PATH == SEED == DATA / "exploration_cards.json"
    assert EXAMPLES_PATH == DATA / "intent_examples.json"
    assert SCHEMA_PATH.is_file() and DATA_PATH.is_file() and EXAMPLES_PATH.is_file()
    assert DATASET == CASES / "workflow_eval.json"
    assert DEFAULT_DATASET == CASES / "rag_eval.json"
    assert RUNS != REPORTS and (REPORTS / "intent-evaluation-live-v4.json").is_file()
    assert (REPORTS / "TEST_REPORT.md").is_file()
    assert (REPORTS / "browser").is_dir()
    assert dataset("baseline")["cases"]
    for name in ("agent_eval.json", "intent_eval.json", "workflow_eval.json", "rag_eval.json",
                 "005-plan-constraints.json"):
        cases = json.loads((CASES / name).read_bytes())["cases"]
        ids = [case["id"] for case in cases]
        assert ids and all(ids) and len(ids) == len(set(ids)), name


def test_windows_entry_points_still_resolve():
    for entry in ("启动", "停止", "安装依赖", "对外访问", "备份云端数据库"):
        text = (ROOT / (entry + ".cmd")).read_text(encoding="utf-8-sig")
        relative = re.search(r'%~dp0([^"]+\.ps1)', text).group(1)
        assert (ROOT / Path(relative.replace("\\", "/"))).is_file(), entry
    assert (ROOT / "workflows/check.py").is_file()
    assert "workflows\\check.py" in (ROOT / "验收.cmd").read_text(encoding="utf-8-sig")
