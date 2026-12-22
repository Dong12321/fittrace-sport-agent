"""Run the local acceptance checks. No server, real account or API key is required."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from xml.etree import ElementTree

if __package__:
    from .review import BASELINE, case_delta, require_original_tests, review_report, summarize
else:
    from review import BASELINE, case_delta, require_original_tests, review_report, summarize

ROOT = Path(__file__).resolve().parents[1]
PY = sys.executable
TESTS = "evals/tests"
SCRIPTS = "evals/scripts"
PLAN_TESTS = [
    f"{TESTS}/backend/test_plan_limits.py", f"{TESTS}/integration/test_plan_contract.py",
    f"{TESTS}/backend/test_plan_availability.py", f"{TESTS}/backend/test_plan_request.py",
    f"{TESTS}/integration/test_plan_constraints.py", f"{TESTS}/integration/test_intake_prerequisites.py",
    f"{TESTS}/integration/test_coaching_workflow.py", f"{TESTS}/integration/test_nutrition_weight.py",
    f"{TESTS}/integration/test_conversation.py", f"{TESTS}/integration/test_selection.py",
    f"{TESTS}/integration/test_return_to_training.py",
    f"{TESTS}/backend/test_store.py",
]


def input_hashes(root):
    """Record reproducible inputs without scanning runtime, secrets or build outputs."""
    files = set()
    for pattern in ("src/*.py", "src/backend/**/*.py", "src/backend/codex-output.schema.json",
                    "src/rag/*.py", "src/data/*.json", "src/frontend/src/**/*", "src/frontend/*.js",
                    "src/frontend/index.html", "src/frontend/package*.json",
                    "src/miniapp/**/*.js", "src/miniapp-connectivity/**/*.js",
                    "evals/baselines/*.json", "evals/cases/*.json", "evals/scripts/*.py",
                    "evals/tests/**/*.py", "evals/tests/**/*.cjs", "evals/tests/**/*.mjs",
                    "workflows/*.py", "pytest.ini"):
        files.update(path for path in root.glob(pattern) if path.is_file() and not path.is_symlink())
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(files)}


def changed_inputs(before, after):
    return sorted(key for key in before.keys() | after.keys() if before.get(key) != after.get(key))


def steps(scope, out):
    if scope in ("full", "quick", "plan"):
        targets = {"quick": [f"{TESTS}/backend/test_plan_request.py", f"{TESTS}/backend/test_plan_availability.py",
                             f"{TESTS}/backend/test_plan_limits.py", f"{TESTS}/test_layout.py",
                             f"{TESTS}/test_review.py"], "plan": PLAN_TESTS, "full": [TESTS]}[scope]
        yield "python", [PY, "-m", "pytest", "-q", "--tb=short", "--junitxml", out / "pytest.xml", *targets]
    if scope in ("full", "quick"):
        yield "javascript", ["node", "--test", "--test-reporter=tap", f"{TESTS}/web/api.test.mjs",
                             f"{TESTS}/miniapp/client.test.cjs", f"{TESTS}/connectivity/connectivity.cjs"]
    if scope == "full":
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm") or "npm"
        yield "build", [npm, "--prefix", "src/frontend", "run", "build"]
        yield "smoke", [PY, f"{SCRIPTS}/smoke_local.py"]
    if scope in ("plan", "evals", "full", "boundary"):
        yield "boundary", [PY, f"{SCRIPTS}/probe_boundaries.py", "--output", out / "boundary.json"]
    if scope in ("full", "evals"):
        yield "agent", [PY, f"{SCRIPTS}/evaluate_agent.py", "--profiles", "evals/cases/plan_profiles.json",
                        "--output", out / "agent.json"]
        yield "users", [PY, f"{SCRIPTS}/evaluate_five_users.py", "--output", out / "users.json"]
        yield "workflow", [PY, f"{SCRIPTS}/evaluate_workflow.py", "--output-dir", out]
        yield "rag", [PY, "-m", "rag.evaluate", "--output", out / "rag.json"]
    if scope in ("plan", "full", "evals"):
        yield "intent", [PY, f"{SCRIPTS}/evaluate_intents.py", "--output", out / "intent.json"]
    if scope == "legacy":
        yield "legacy", [PY, f"{SCRIPTS}/evaluate_agent.py", "--output", out / "legacy.json"]


def read_result(name, out, log, scope):
    """Parse case-level results even for commands returning zero."""
    if name == "python":
        tests = ElementTree.parse(out / "pytest.xml").findall(".//testcase")
        names = [t.get("classname", "") + "." + t.get("name", "") for t in tests]
        failed = [name for t, name in zip(tests, names)
                  if any(t.find(tag) is not None for tag in ("skipped", "failure", "error"))]
        if not tests:
            raise ValueError("Python 测试结果为空")
        if scope == "full":
            require_original_tests("python", names)
        return f"{len(tests)-len(failed)}/{len(tests)}", {"pytest": case_delta(failed)}
    if name == "javascript":
        output = log.read_text(encoding="utf-8", errors="replace")
        counts = dict(re.findall(r"^# (pass|tests) (\d+)", output, re.M))
        names = [re.sub(r"\\+", "/", name) for name in re.findall(r"^# Subtest: (.+)$", output, re.M)]
        require_original_tests("javascript", names)
        if len(names) != int(counts["tests"]) or counts["pass"] != counts["tests"]:
            raise ValueError("JavaScript 存在漏测、跳过或失败项")
        return f"{counts['pass']}/{counts['tests']}", {}
    if name in ("build", "smoke"):
        return ("网页生产构建" if name == "build" else "首页、静态资源、认证、评测入口、知识库"), {}
    names = ["workflow-acceptance-rag", "workflow-acceptance-wiki"] if name == "workflow" else [name]
    details, changes = [], {}
    for stem in names:
        data = json.loads((out / (stem + ".json")).read_bytes())
        # Current conversational acceptance requires every boundary and intent.
        # Legacy reports can still be reviewed using their original comparison.
        detail, delta = review_report(stem, data, strict=stem in {"boundary", "intent"})
        label = stem.split("-")[-1] + " " if name == "workflow" else ""
        details.append(label + detail)
        changes.update(delta)
    return " · ".join(details), changes


def run(scope, out, tmp):
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("SPORT_AGENT_", "BAILIAN_", "DASHSCOPE_", "PYTEST_")) and k != "PYTHONOPTIMIZE"}
    env.update(PYTHONPATH=str(ROOT / "src"), PYTHONUTF8="1", PYTHONIOENCODING="utf-8",
               PYTHONDONTWRITEBYTECODE="1", SPORT_AGENT_RUNTIME_DIR=str(tmp),
               SPORT_AGENT_DB=str(tmp / "test.sqlite3"), SPORT_AGENT_WIKI_DB=str(tmp / "wiki.sqlite3"),
               SPORT_AGENT_CONFIG_FILE=str(tmp / "no-credentials.env"), npm_config_offline="true")
    rows = []
    for name, command in steps(scope, out):
        start = time.monotonic()
        print(f"正在执行 {name}", flush=True)
        log = out / (name + ".log")
        code, changes = None, {}
        try:
            with log.open("wb") as stream:
                code = subprocess.run(command, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                      timeout=1200, check=False).returncode
            detail, changes = read_result(name, out, log, scope)
            ok = code == 0 and not any(d["blocking"] for d in changes.values())
            if code and name in ("smoke", "build"):
                detail += f"失败，退出码 {code}"
        except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError, ElementTree.ParseError) as exc:
            ok, detail = False, f"检查未完成，{exc}"
        rows.append(dict(name=name, passed=ok, exit_code=code, detail=detail, changes=changes,
                         seconds=round(time.monotonic() - start, 1), log=log.name))
        label = "有遗留" if ok and any(d["still_failing"] for d in changes.values()) else "通过" if ok else "失败"
        print(f"  {label}  {detail}  {rows[-1]['seconds']}s", flush=True)
        if not ok:
            print(f"  见 {log}", flush=True)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scope", nargs="?", choices=["quick", "plan", "full", "evals", "legacy", "boundary"], default="full")
    scope = parser.parse_args().scope
    timestamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    out = ROOT / "evals" / "runs" / f"{timestamp}-{scope}"
    out.mkdir(parents=True)
    print(f"本次离线验收保存到 {out}", flush=True)
    before = input_hashes(ROOT)
    with tempfile.TemporaryDirectory(prefix="xunlian-verify-") as folder:
        rows = run(scope, out, Path(folder))
    changed = changed_inputs(before, input_hashes(ROOT))
    (out / "inputs.json").write_text(json.dumps({"sha256": before, "changed": changed},
                                              ensure_ascii=False, indent=2), encoding="utf-8")
    if changed:
        rows.append(dict(name="inputs", passed=False, exit_code=None, seconds=0, log="inputs.json",
                         detail="执行期间有输入变动，请固定版本后复测　" + "、".join(changed[:3]), changes={}))
    success = bool(rows) and all(r["passed"] for r in rows)
    review = summarize(rows)
    verdict = "未通过" if not success else "本轮通过，仍有已知失败" if review["still_failing"] else "通过"
    title = f"循练离线验收 · {scope} · {verdict}"
    lines = [f"# {title}", "", f"下一步建议　{review['next_step']}", "",
             "仅运行所选范围，使用隔离数据。未调用付费模型，未部署或进行微信真机测试。",
             "参照 2026-12-19 改动前的结果。可核对[本次输入与变化](inputs.json)及[任务待办](../../../tasks/BACKLOG.md)。"]
    if scope in {"full", "evals", "legacy"}:
        lines.append("agent 使用补齐缺项的档案，legacy 单独重放原始输入。两组不能合并计算。")
    if scope in {"full", "evals", "plan", "boundary"}:
        lines.append("全部边界题都必须通过，包含 P01、W03 和 E01。")
    lines.extend(["", "| 检查 | 状态 | 证据 | 耗时 |", "|---|---|---|---|"])
    for row in rows:
        known = any(d["still_failing"] for d in row["changes"].values())
        label = "未通过" if not row["passed"] else "有遗留" if known else "通过"
        lines.append(f"| [{row['name']}]({row['log']}) | {label} | {row['detail']} | {row['seconds']}s |")
    lines.extend(["", "## 逐题变化", ""])
    for key, title_key in [("new_failures", "新增失败"), ("recovered", "已恢复"), ("still_failing", "仍未通过")]:
        for group, ids in review[key].items():
            lines.append(f"- {title_key} · {group}　" + "、".join(ids))
    if not any(review[key] for key in ("new_failures", "recovered", "still_failing")):
        lines.append("本次已解析结果中没有逐题差异。未完成的步骤和未选范围不作通过判断。")
    (out / "summary.json").write_text(json.dumps(dict(scope=scope, passed=success, checks=rows,
                                                      baseline=BASELINE["date"], review=review),
                                                   ensure_ascii=False, indent=2), encoding="utf-8")
    report = out / "验收结果.md"
    report.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(title, report, sep="\n")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main())
