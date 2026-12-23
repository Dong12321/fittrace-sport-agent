"""Offline measurement only. Never replaces the original acceptance gate or trains on mistakes."""
import argparse
import asyncio
from collections import Counter
import csv
from datetime import datetime
import hashlib
import json
from pathlib import Path

if __package__:
    from .evaluate_intents import evaluate_cases, summarize_rows
    from .intent_corpus import EXAMPLES, LEGACY, ROOT, LABELS, bigram_audit, digest, load_frozen, read
else:
    from evaluate_intents import evaluate_cases, summarize_rows
    from intent_corpus import EXAMPLES, LEGACY, ROOT, LABELS, bigram_audit, digest, load_frozen, read

TITLES = {"core": "独立编写", "speech": "口语扰动", "quote": "引述干扰"}
NAMES = {
    "safety": "安全", "cancel_draft": "撤销草稿", "progress_review": "查历史 / 复盘",
    "training_record": "训练记录", "plan_adjust": "修改计划", "plan_create": "新建计划",
    "sport_qa": "运动问答", "clarify": "需澄清",
}


def checked(rows, inputs):
    """Never trust a saved correct bit, coverage total, or previously printed score."""
    by_id = {r["id"]: r for r in rows}
    if len(rows) != len(by_id) or len(rows) != len(inputs) or set(by_id) != {c["id"] for c in inputs}:
        raise ValueError("different, duplicate or missing case IDs")
    for case in inputs:
        row = by_id[case["id"]]
        if (row["expected"] != case["intent"] or row["expected_secondary"] != case.get("secondary_intents", [])
                or row["text"] != case["text"] or row["sport"] != case["sport"] or row["family"] != case["family"]
                or row["predicted"] not in LABELS or not set(row["predicted_secondary"]) <= set(LABELS)
                or row["topic"] != case["topic"] or row.get("quoted_id") != case.get("quoted_id")
                or row["review_id"] != digest(row["id"])[:16]
                or row["correct"] != (row["predicted"] == row["expected"])):
            raise ValueError("unaligned result: " + row["id"])
        if not row["stages"] or any(
            s["status"] == "unavailable" or (s["layer"] == "model" and s["status"] != "skipped")
            or s.get("mode") == "dense" for s in row["stages"]
        ):
            raise ValueError("unexpected online or failed stage: " + row["id"])
    return by_id


def load_previous(folder, suites, manifest):
    summary = read(folder / "metrics.json")
    if summary["frozen_inputs"] != manifest or summary["mode"] != "offline":
        raise ValueError("only a complete aligned offline run may be used for comparison")
    rows = [json.loads(line) for line in (folder / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    if digest(rows) != summary["trace_sha256"] or set(r["suite"] for r in rows) != set(suites):
        raise ValueError("trace mismatch")
    return {name: checked([r for r in rows if r["suite"] == name], cases) for name, cases in suites.items()}


def compare(rows, previous):
    fixed, lost = [], []
    for row in rows:
        old = previous[row["id"]]
        if old["correct"] != row["correct"]:
            (fixed if row["correct"] else lost).append(row["id"])
    return {"previous_correct": sum(r["correct"] for r in previous.values()), "recovered": fixed, "regressed": lost}


def matches_both(row):
    return row["correct"] and sorted(row["expected_secondary"]) == sorted(row["predicted_secondary"])


def metrics(rows, base=None, previous=None):
    stats = summarize_rows(rows)
    for key in ("cases", "failures", "mode"):
        stats.pop(key)
    multi = [r for r in rows if r["expected_secondary"]]
    wrong = [r for r in rows if not r["correct"]]
    stats.update(
        correct=len(rows) - len(wrong),
        joint_correct=sum(map(matches_both, rows)),
        multi_count=len(multi),
        multi_joint_correct=sum(map(matches_both, multi)),
        safety_misses=sum(r["expected"] == "safety" for r in wrong),
        fallback_count=sum(r["method"] == "safe-fallback-v1" for r in rows),
        errors_by_method=dict(Counter(r["method"] for r in wrong)),
        rule_errors=sum(r["method"] == "rules-v2" for r in wrong),
        errors_by_topic=dict(Counter(r["topic"] for r in wrong).most_common()),
    )
    if base is not None:
        stats["paired"] = {
            "base_correct": sum(r["correct"] for r in base.values()),
            "lost": sum(base[r["family"]]["correct"] and not r["correct"] for r in rows),
            "recovered": sum(not base[r["family"]]["correct"] and r["correct"] for r in rows),
            "changed_label": sum(base[r["family"]]["predicted"] != r["predicted"] for r in rows),
        }
    if previous is not None:
        stats["comparison"] = compare(rows, previous)
    return stats


def review_reason(row, regressed):
    if not row["correct"] and row["expected"] == "safety":
        return "优先复核"
    if row["id"] in regressed:
        return "版本差异"
    if not matches_both(row):
        return "标签不一致"
    if row["method"] == "safe-fallback-v1":
        return "兜底"
    if int(digest(row["id"])[:8], 16) % 20 == 0:
        return "对照抽查"
    return ""


def write_queue(path, rows, regressed):
    """Queue is unreviewed. Do not show labels to the person doing the first pass."""
    selected = [(review_reason(r, regressed), r) for r in rows]
    selected = [(reason, r) for reason, r in selected if reason]
    priority = ("优先复核", "版本差异", "标签不一致", "兜底", "对照抽查")
    selected.sort(key=lambda x: (priority.index(x[0]), digest(x[1]["id"])))
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["样本编号", "组别", "专项", "用户输入", "人工主意图", "人工次意图", "原因", "是否需进一步核对"])
        for _, row in selected:
            writer.writerow([digest(row["id"])[:16], TITLES[row["suite"]], row["sport"], row["text"], "", "", "", ""])
    return dict(Counter(reason for reason, _ in selected))


def write_inputs(path, rows):
    """Human-readable, paired evaluation data with no predictions or confidence values."""
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["题目编号", "基础题编号", "组别", "专项", "主题", "用户输入", "预期主意图", "预期次意图", "引述题编号"])
        for row in sorted(rows, key=lambda r: (r["family"], list(TITLES).index(r["suite"]))):
            writer.writerow([row["id"], row["family"], TITLES[row["suite"]], row["sport"], row["topic"],
                             row["text"], NAMES[row["expected"]],
                             "、".join(NAMES[s] for s in row["expected_secondary"]), row.get("quoted_id", "")])


def document(report):
    groups = report["groups"]
    lines = [
        "# 循练意图扩展评测", "",
        "仅测离线分类器。未请求嵌入或大模型服务，未验证线上准确率、建议质量和真实用户体验。",
        "每条合成基础题衍生两个变体，三组分别计分。原有 64 题及匹配样例没有加入计分。",
        f"字符二元组 Jaccard 相似度最高值，基础题之间为 {report['bigram_max']['within']:.3f}，"
        f"基础题与旧题、匹配样例之间为 {report['bigram_max']['reference']:.3f}。仅检查字面相似度。", "",
        "| 组别 | 主意图 | Macro-F1 | 安全召回 | 联合正确 | 多意图联合正确 | 规则误判 | 兜底 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for name, s in groups.items():
        lines.append(f"| {TITLES[name]} | {s['correct']}/{s['case_count']} ({s['primary_accuracy']:.2%}) | "
                     f"{s['macro_f1']:.4f} | {s['safety_recall']:.2%} | {s['joint_correct']} | "
                     f"{s['multi_joint_correct']}/{s['multi_count']} | {s['rule_errors']} | {s['fallback_count']} |")
    lines.extend(["", "联合正确要求主标签和全部次标签同时一致。规则误判只计规则直接返回的主意图错误。", "",
                  "## 基础题的分类表现", "", "| 预期意图 | 数量 | 正确 | 精确率 | 召回率 | F1 |",
                  "|---|---:|---:|---:|---:|---:|"])
    for label, stats in groups["core"]["per_intent"].items():
        n = groups["core"]["confusion"].get(label, {}).get(label, 0)
        lines.append(f"| {NAMES[label]} | {stats['support']} | {n} | {stats['precision']:.2%} | "
                     f"{stats['recall']:.2%} | {stats['f1']:.4f} |")
    errors = groups["core"]["errors_by_method"]
    lines.extend(["", "基础题主意图误判按最终返回方法分组。"])
    lines.extend(f"- `{key}` {value} 条" for key, value in errors.items())
    lines.extend(["", "## 同题比较", ""])
    for name, s in groups.items():
        if "comparison" in s:
            delta = s["comparison"]
            lines.append(f"- {TITLES[name]}基准正确 {delta['previous_correct']} 条，当前正确 {s['correct']} 条。"
                         f"由错转对 {len(delta['recovered'])} 条，由对转错 {len(delta['regressed'])} 条。")
        if "paired" in s:
            delta = s["paired"]
            lines.append(f"- 对比同版本基础题，加入{TITLES[name]}后有 {delta['lost']} 条由对转错，"
                         f"{delta['recovered']} 条由错转对，{delta['changed_label']} 条预测变化。")
    lines.extend(["", "## 待人工复核", "",
                  "复核清单尚未标注。按编号关联 trace.jsonl 的 review_id，核对规则、降级及预期标签。"])
    lines.extend(f"- {key} {value} 条" for key, value in report["queue"].items())
    return "\n".join(lines) + "\n"


async def run(out, comparison=None):
    if out.exists():
        raise FileExistsError(out)
    suites, manifest = load_frozen()
    previous = load_previous(comparison, suites, manifest) if comparison else None
    groups, all_rows, base, regressed = {}, [], None, set()
    for name, cases in suites.items():
        batch = await evaluate_cases(cases, live=False)
        rows = [{**case, **trace, "review_id": digest(case["id"])[:16], "suite": name}
                for case, trace in zip(cases, batch["cases"], strict=True)]
        by_id = checked(rows, cases)
        stats = metrics(rows, base, previous[name] if previous else None)
        if name == "core":
            base = by_id
        regressed.update(stats.get("comparison", {}).get("regressed", []))
        groups[name] = stats
        all_rows.extend(rows)
    out.mkdir(parents=True, exist_ok=False)
    with (out / "trace.jsonl").open("w", encoding="utf-8") as handle:
        for row in all_rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    write_inputs(out / "评测题库.csv", all_rows)
    queue = write_queue(out / "待复核.csv", all_rows, regressed)
    src = ROOT / "src"
    sources = sorted((src / "backend" / "app").glob("*.py")) + [src / "project_paths.py"]
    report = {
        "mode": "offline", "frozen_inputs": manifest, "trace_sha256": digest(all_rows),
        "bigram_max": bigram_audit(suites["core"], read(EXAMPLES)["examples"] + read(LEGACY)["cases"]),
        "source_sha256": {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
        "groups": groups, "queue": queue,
    }
    if previous:
        report["previous_trace_sha256"] = read(comparison / "metrics.json")["trace_sha256"]
    (out / "metrics.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (out / "评测结果.md").write_text(document(report), encoding="utf-8")
    print(document(report))
    print(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Independent synthetic offline benchmark. No live calls.")
    parser.add_argument("--compare", type=Path, help="previous expansion run with the same frozen inputs")
    parser.add_argument("--output-dir", type=Path, help="new directory only")
    args = parser.parse_args()
    target = args.output_dir or ROOT / "evals" / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S-%f-intent-xl")
    asyncio.run(run(target, args.compare))
