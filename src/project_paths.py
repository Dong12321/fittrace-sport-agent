"""Shared locations for the app and its offline checks, independent of the caller's cwd."""
import os
from pathlib import Path

SRC = Path(__file__).resolve().parent
ROOT = SRC.parent
DATA = SRC / "data"
CASES = ROOT / "evals" / "cases"
REPORTS = ROOT / "evals" / "reports"
RUNS = ROOT / "evals" / "runs"


def runtime_dir() -> Path:
    # Tests set a different directory per case, after imports.
    return Path(os.environ.get("SPORT_AGENT_RUNTIME_DIR", ROOT / "runtime"))
