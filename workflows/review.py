"""Compare synthetic, offline results with the frozen, pre-change reference."""
import hashlib
import json
import math
from collections import Counter
from pathlib import Path


EVALS = Path(__file__).resolve().parents[1] / "evals"
BASELINE = json.loads((EVALS / "baselines/offline-20261219.json").read_bytes())
ORIGINAL_TESTS = json.loads((EVALS / "baselines/tests-20261218.json").read_bytes())
# These are scoped out of the current training-plan task, not counted as passes.
# The strict boundary command still fails on either. See tasks/BACKLOG.md.
TRACKED_OTHER_TASKS = {"W03", "E01"}


def require_original_tests(suite, current):
    """Check identity, not just totals. Newly added tests cannot replace old ones."""
    if suite == "python":
        original = [f"{module}.{test}" for module, tests in ORIGINAL_TESTS[suite].items() for test in tests]
        minimum = BASELINE["python_full_min"]
    elif suite == "javascript":
        original = ORIGINAL_TESTS[suite]
        minimum = BASELINE["javascript_min"]
    else:
        raise ValueError(f"未知测试范围 {suite}")
    if len(original) != minimum or ORIGINAL_TESTS["source"] != BASELINE["sources"]["full"]:
        raise ValueError("原测试清单与对照记录不一致")
    counts = Counter(current)
    missing = [name for name in original if not counts[name]]
    duplicates = [name for name in counts if counts[name] > 1]
    if missing or duplicates:
        raise ValueError(f"{suite} 缺少 {len(missing)} 项 {missing[:3]}，重复 {len(duplicates)} 项 {duplicates[:3]}")


def inputs(filename):
    data = json.loads((EVALS / "cases" / filename).read_bytes())
    canonical = json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    if hashlib.sha256(canonical.encode()).hexdigest() != BASELINE["input_sha256"][filename]:
        raise ValueError(f"{filename} 与参照版本不同，请分组重建可比条件")
    return data


def index(rows, expected):
    ids = [row["id"] for row in rows]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("题集为空或存在重复题号")
    if set(ids) != set(expected):
        raise ValueError(f"题号不匹配，缺失 {sorted(set(expected)-set(ids))}，多出 {sorted(set(ids)-set(expected))}")
    return dict(zip(ids, rows))


def case_delta(current, previous=(), *, observed=()):
    """A recovery can never cancel a newly failed case. New failures always block."""
    now, before = set(current), set(previous)
    return {
        "new_failures": sorted(now - before),
        "recovered": sorted(before - now),
        "still_failing": sorted(now & before),
        "blocking": sorted(now - (set(observed) & before)),
    }


def review_report(name, data, *, strict=False):
    """Return a human summary and machine-readable changes, keyed by test family."""
    rows = data["cases"]
    n = len(rows)
    if data["case_count"] != n or not n:
        raise ValueError("题数与明细不一致")
    if name == "intent":
        if data["mode"] != "offline-rules-and-exact-examples":
            raise ValueError("意图评测模式不可比")
        questions = {q["id"]: q for q in inputs("intent_eval.json")["cases"]}
        by_id = index(rows, questions)
        primary, secondary = [], []
        for key, row in by_id.items():
            q = questions[key]
            if row["expected"] != q["intent"] or sorted(row["expected_secondary"]) != sorted(q.get("secondary_intents", [])):
                raise ValueError(f"{key} 意图标签变化")
            if row["predicted"] != q["intent"]:
                primary.append(key)
            if sorted(row["predicted_secondary"]) != sorted(row["expected_secondary"]):
                secondary.append(key)
        if (not math.isclose(data["primary_accuracy"], (n - len(primary)) / n, abs_tol=0.0001)
                or not math.isclose(data["secondary_exact_accuracy"], (n - len(secondary)) / n, abs_tol=0.0001)):
            raise ValueError("意图汇总与逐题结果不一致")
        old = BASELINE["intent_primary_failed"]
        old_secondary = BASELINE["intent_secondary_failed"]
        # All planning and adjustment requests, plus explicit refusals, are acceptance criteria.
        required = {row["id"] for row in rows if row["expected"] in {"plan_create", "plan_adjust"}} | {"eval_qa_08"}
        changes = {
            "主意图": case_delta(primary, old, observed=set(old) - required),
            "次意图": case_delta(secondary, old_secondary, observed=set(old_secondary) - required),
        }
        return f"主意图 {n-len(primary)}/{n}（{(n-len(primary))/n:.2%}），次意图 {n-len(secondary)}/{n}", changes

    if name == "rag":
        labels = {q["id"]: q for q in inputs("rag_eval.json")["cases"]}
        ranks = BASELINE["rag_first_rank"]
        current = index(rows, ranks)
        reciprocal = []
        for key, row in current.items():
            q = labels[key]
            if row["question"] != q["question"] or row["expected_any_ids"] != q["expected_any_ids"]:
                raise ValueError(f"{key} 检索题目或标签不一致")
            rank = next((i for i, item in enumerate(row["evidence_ids"][:5], 1)
                         if item.split("::", 1)[0] in q["expected_any_ids"]), None)
            if rank != row["first_relevant_rank"] or row["hit_at_5"] is not (rank is not None):
                raise ValueError(f"{key} 检索排名与证据不一致")
            reciprocal.append(1 / rank if rank else 0)
        misses = [key for key, row in current.items() if row["hit_at_5"] is not True]
        if (data["k"] != 5 or not math.isclose(data["mrr_at_5"], sum(reciprocal)/n, abs_tol=0.00001)
                or not math.isclose(data["hit_at_5"], (n-len(misses))/n, abs_tol=0.00001)):
            raise ValueError("检索汇总与明细不一致")
        down = [key for key, row in current.items() if row.get("first_relevant_rank") and row["first_relevant_rank"] > ranks[key]]
        up = [key for key, row in current.items() if row.get("first_relevant_rank") and row["first_relevant_rank"] < ranks[key]]
        detail = f"命中 {n-len(misses)}/{n}，MRR@5 {data['mrr_at_5']:.4f}，排名下降 {len(down)}，提升 {len(up)}"
        return detail, {"检索": {**case_delta(misses), "rank_down": down, "rank_up": up}}

    previous, observed = [], []
    if name == "boundary":
        expected = BASELINE["boundary_ids"]
        diagnostics = {r["id"] for r in rows if r.get("diagnostic_only")}
        if diagnostics != set(BASELINE["boundary_diagnostics"]):
            raise ValueError("辅助诊断范围变化")
        if not data["isolated_database"] or data["production_code_modified"]:
            raise ValueError("隔离或源文件检查未通过")
        previous = BASELINE["boundary_failed"]
        if not strict:
            observed = TRACKED_OTHER_TASKS
    elif name == "users":
        expected = BASELINE["users"]
        if data["database_isolated"] is not True or data["external_video_live"] is not False or data["synthetic_users"] != n:
            raise ValueError("合成用户或隔离条件不一致")
    elif name in ("agent", "legacy"):
        expected = {r["id"]: r["question"] for r in inputs("agent_eval.json")["cases"]}
        if any(row["question"] != expected.get(row["id"]) for row in rows):
            raise ValueError("Agent 输入问题与原题不一致")
        if name == "agent":
            supplemented = inputs("plan_profiles.json")["profiles"]
            if data["supplemented_profiles"] != supplemented:
                raise ValueError("补充档案与对照组不一致")
        else:
            if data.get("supplemented_profiles"):
                raise ValueError("旧题不得使用补充档案")
            previous = BASELINE["legacy_failed"]
    elif name.startswith("workflow-acceptance-"):
        expected = [r["id"] for r in inputs("workflow_eval.json")["cases"]]
        if data["knowledge_mode"] != name.split("-")[-1]:
            raise ValueError("知识模式与结果文件不匹配")
    else:
        raise ValueError(f"无法解释的报告 {name}")
    by_id = index(rows, expected)
    if name != "boundary":
        if data["provider"] != "demo":
            raise ValueError("生成模式不一致")
        for key, row in by_id.items():
            checks = row["checks"]
            results = list(checks.values()) if isinstance(checks, dict) else [check["passed"] for check in checks]
            if not results or any(not isinstance(value, bool) for value in results) or row["passed"] is not all(results):
                raise ValueError(f"{key} 逐项检查与结论不一致")
    failures = [key for key, row in by_id.items() if row["passed"] is not True]
    if n - len(failures) != data["passed_count"]:
        raise ValueError("通过数和逐题结果不一致")
    detail = f"{n-len(failures)}/{n}"
    if name == "boundary":
        detail += f"（含 {len(diagnostics)} 项辅助诊断）"
    if failures:
        detail += "，未通过 " + "、".join(failures)
    return detail, {name: case_delta(failures, previous, observed=observed)}


def summarize(rows):
    """Use only evidence produced in this run. Don't promote a passing total to a product claim."""
    groups = {name: delta for row in rows for name, delta in row.get("changes", {}).items()}
    failures = [r["name"] for r in rows if not r["passed"]]
    blocking = [item for change in groups.values() for item in change["blocking"]]
    if failures:
        next_step = "复现并定位 " + "、".join(blocking[:3] or failures[:3])
    elif "W03" in groups.get("boundary", {}).get("still_failing", []):
        next_step = "下一项待办 W03。在临时库对照“卧推 60kg”和“体重 60kg”，核对饮食追问里的体重来源。"
    elif "E01" in groups.get("boundary", {}).get("still_failing", []):
        next_step = "下一项待办 E01。用合法调用树与两个节点互指的记录对照检查审计结果。"
    else:
        next_step = "按当前任务核对尚未覆盖的业务条目，已完成则查看待办"
    return {"failed_steps": failures, "next_step": next_step,
            "new_failures": {k: v["new_failures"] for k, v in groups.items() if v["new_failures"]},
            "recovered": {k: v["recovered"] for k, v in groups.items() if v["recovered"]},
            "still_failing": {k: v["still_failing"] for k, v in groups.items() if v["still_failing"]}}
