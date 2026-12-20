"""Run versioned workflow checks against isolated users and databases."""
import asyncio
import hashlib
import json
import tempfile
from pathlib import Path
from uuid import uuid4

from pydantic import Field
from typing import Literal

from project_paths import CASES, DATA, SRC
from .agent import AgentRunError, lookup_knowledge, run_chat
from .mcp_client import execute_confirmed_record
from .models import SessionRequest, StrictModel, ToolConfirmation
from .store import Store, now
from .tracing import redact, stamp, trace
from .regression import behavioral_checks

DATASET = CASES / "workflow_eval.json"


class BatchRequest(StrictModel):
    case_id: str | None = Field(default=None, max_length=80)
    provider: Literal["demo", "bailian"] = "demo"
    knowledge_mode: Literal["rag", "wiki"] = "rag"
    suite: Literal['reviewed', 'baseline', 'all'] = 'all'


def dataset(suite='all'):
    baseline = json.loads(DATASET.read_text(encoding='utf-8'))
    cases = [] if suite == 'reviewed' else [dict(case, source='baseline') for case in baseline['cases']]
    if suite != 'baseline':
        cases.extend(Store().regression_cases())
    return {'version': baseline['version'] + '+human-reviewed-v1', 'cases': cases}


def digest(value):
    return hashlib.sha256(value).hexdigest()[:12]


def knowledge_version(mode):
    if mode == "wiki":
        from wiki import knowledge_summary
    else:
        from rag import knowledge_summary
    catalog = knowledge_summary()
    items = catalog["documents"] if mode == "wiki" else catalog["chunks"]
    return digest(json.dumps(items, ensure_ascii=False, sort_keys=True).encode())


def compare_queries(original, rewritten, sport, mode, target_ids=()):
    def evaluate(query):
        items = lookup_knowledge(query[:4000], sport, mode)["evidence"]
        matches = [rank for rank, item in enumerate(items, 1)
                   if (item.get("parent_id") or item["id"]) in target_ids]
        return {"query": query, "results": [
            {"id": item["id"], "document_id": item.get("parent_id") or item["id"],
             "title": item["title"], "score": item["score"]} for item in items],
            "first_hit": min(matches, default=None) if target_ids else None}
    return {"original": evaluate(original), "rewritten": evaluate(rewritten),
            "mode": mode, "target_ids": list(target_ids), "knowledge_version": knowledge_version(mode)}


async def evaluate_case(case, db_path, settings):
    # A registered user owns the selected sport; arbitrary user IDs otherwise fall back to legacy's sport.
    owner = Store(path=db_path).register("eval-user", "isolated-evaluation-only")
    store = Store(path=db_path, user_id=owner["id"])
    store.save_profile({**store.profile(), **case.get("profile", {})})
    for index, session in enumerate(case.get("sessions", [])):
        store.record_session(SessionRequest.model_validate({**session, "idempotency_key": f"fixture-{index:03}"}))
    if active := case.get('active_plan'):
        active = {**active, 'id': 'eval-active-plan', 'status': 'active'}
        with store.connection() as connection:
            connection.execute('INSERT INTO plans (id,body,base_version,created_at,user_id) VALUES (?,?,?,?,?)',
                (active['id'], json.dumps(active, ensure_ascii=False), active.get('base_version', 0), now(), store.user_id))
    for turn in case.get('history', []):
        store.save_run({**turn, 'run_id': uuid4().hex})
    if prior := case.get("previous_question"):
        store.save_run({"run_id": uuid4().hex, "message": prior, "answer": "测试前文",
                        "sport": store.profile()["sport"], "knowledge_mode": settings.knowledge_mode,
                        "intent": "sport_qa", "status": "completed"})
    before = len(store.sessions())
    try:
        run = await run_chat(store, case["question"], settings.provider, settings.knowledge_mode,
                             action=case.get("action"), live_external=settings.provider == "bailian")
    except AgentRunError as error:
        run = store.run(error.run_id)
    except Exception as error:
        root_id = uuid4().hex
        run = {'run_id': uuid4().hex, 'message': case['question'], 'sport': store.profile()['sport'],
               'intent': 'unknown', 'status': 'failed', 'answer': '评测运行发生异常：' + type(error).__name__,
               'trace_meta': {'root_span_id': root_id}, 'trace': [trace('runner', None, '保留失败用例，继续评测其他用例', status='error', parent_span_id=root_id)]}
    checks = []

    def check(key, stage, expected, actual, passed=None):
        checks.append({"key": key, "stage": stage, "expected": expected, "actual": actual,
                       "passed": expected == actual if passed is None else passed})

    check("运行正常结束或进入有效待确认状态", "workflow", True, run.get("status") != "failed")
    checks.extend(audit_trace(run))
    checks.extend(behavioral_checks(run, case))
    if "workflow_status" in case:
        workflow = run.get("workflow") or {}
        check("每轮追问不超过三项", "workflow", True, len(workflow.get("questions", [])) <= 3)
        if case["workflow_status"] == "waiting_information":
            check("缺失信息有明确问题", "workflow", True,
                  bool(workflow.get("missing")) and bool(workflow.get("questions")))
    if "secondary_intents" in case:
        check("次意图", "intent", sorted(case["secondary_intents"]), sorted(run.get("secondary_intents", [])))
    rewrite = next((t for t in run["trace"] if t["node"] == "rewrite"), {})
    query = rewrite.get("output", {}).get("retrieval_query", "")
    comparison = None
    if terms := case.get("retained_terms"):
        check("重写保留关键条件", "rewrite", terms, [term for term in terms if term in query])
    if query and case.get("compare_retrieval"):
        comparison = await asyncio.to_thread(compare_queries, case["question"], query, run["sport"],
                                             settings.knowledge_mode, case.get("documents", []))
        if case.get("documents"):
            raw, rewritten = comparison["original"]["first_hit"], comparison["rewritten"]["first_hit"]
            check("重写后命中目标资料", "retrieve", True, rewritten is not None)
            check("首个命中排名没有下降", "retrieve", f"排名 ≤ {raw}" if raw else "命中前五",
                  rewritten, rewritten is not None and (raw is None or rewritten <= raw))
    calls = [t for t in run["trace"] if t["node"] == "tool_call" and t.get("input")]
    actual = [t["input"]["tool"] for t in calls]
    for call in calls:
        inputs = call["input"]
        expected = case.get("arguments", {}).get(inputs["tool"])
        if expected is not None:
            check("工具参数 " + inputs["tool"], "tool_call", expected,
                  {k: arguments.get(k) for k in expected} if isinstance(arguments := inputs.get("arguments"), dict) else arguments)
        if inputs["tool"] == "search_tutorial_videos":
            output = call.get("output", {})
            check("视频服务失败时保留可用搜索入口", "tool_call", True,
                  output.get("status") in {"ok", "empty", "preview", "unavailable"}
                  and str(output.get("search_url", "")).startswith("https://search.bilibili.com/"))
        else:
            check("工具执行未发生未处理错误 " + inputs["tool"], "tool_call", True,
                  call.get("status") != "error" and call.get("output", {}).get("status") not in {"invalid_arguments", "unavailable"})
        if settings.provider == "bailian" and inputs.get("selected_by") != "workflow":
            check("模型提供工具调用", "tool_select", "model", inputs.get("selected_by"))
    results = {item["name"]: item["result"] for item in run.get("tool_results", [])}
    for tool, expected in case.get("result_fields", {}).items():
        check("工具结果 " + tool, "tool_call", expected, {key: results.get(tool, {}).get(key) for key in expected})
    if case.get('source') != 'reviewed' or case['intent'] not in {'plan_create', 'plan_adjust'}:
        check("生成训练计划草稿", "validate", case.get("plan", False), bool(run.get("draft_plan")))
    if case.get("plan") and run.get("draft_plan"):
        draft = run["draft_plan"]
        check("满足计划时间上限", "validate", True, draft["total_minutes"] <= case.get("max_minutes", 180))
        if case.get("no_partner"):
            check("计划适用于单人", "validate", True, all(not b["requires_partner"] for b in draft["blocks"]))
    check("没有自动采用计划", "validate", True, store.active_plan() is None)
    check("等待操作时数据库不写入", "tool_interrupt", before, len(store.sessions()))
    if decision := case.get("decision"):
        check("提交前等待用户确认", "tool_interrupt", "waiting_tool", run.get("status"))
        if run.get("status") == "waiting_tool":
            if decision == "cancel":
                run = store.resolve_training_tool(run["run_id"], "cancel")
                check("取消后训练记录数", "tool_cancel", before, len(store.sessions()))
                check("取消状态", "tool_cancel", "cancelled", run["status"])
            else:
                values = ToolConfirmation.model_validate(case["confirmation"]).model_dump()
                result = await execute_confirmed_record(str(store.path), store.user_id, run["run_id"], values)
                if result.get("run"):
                    run = result["run"]
                    await execute_confirmed_record(str(store.path), store.user_id, run["run_id"], values)
                check("重复确认只写一条记录", "tool_execute", before + 1, len(store.sessions()))
                check("确认状态", "tool_execute", "completed", run.get("status"))
    return redact({"id": case["id"], "label": case["label"], "passed": all(c["passed"] for c in checks),
                   "checks": checks, "comparison": comparison, "run": run,
                   'source': case.get('source', 'baseline'), 'source_run_id': case.get('source_run_id'),
                   'original_result': case.get('original_result')})


def audit_trace(run):
    """Evaluate recorded execution, never a model's self-reported quality score."""
    spans = run.get("trace", [])
    ids = [s.get("span_id") for s in spans]
    root = run.get("trace_meta", {}).get("root_span_id")
    # A parent may exist locally yet form a detached cycle. Walk outwards from
    # the run root so disconnected steps can never count as execution evidence.
    children = {}
    for step in spans:
        children.setdefault(step.get("parent_span_id"), []).append(step.get("span_id"))
    reached = set()
    stack = [root]
    while stack:
        node = stack.pop()
        if node not in reached:
            reached.add(node)
            stack.extend(children.get(node, []))
    checks = []

    def add(key, passed):
        checks.append({"key": key, "stage": "trace", "expected": True, "actual": bool(passed), "passed": bool(passed)})

    add("轨迹存在且每个节点有唯一标识", bool(spans) and all(ids) and len(ids) == len(set(ids)))
    add("轨迹父节点可定位", bool(root) and root not in ids and all(key in reached for key in ids))
    add("节点起止时间有效", bool(spans) and all(isinstance(s.get("start_ms"), (int, float))
        and isinstance(s.get("end_ms"), (int, float)) and s["end_ms"] >= s["start_ms"] for s in spans))
    add("安全路由不调用业务工具且不生成计划", run.get("intent") != "safety" or
        (not run.get("draft_plan") and not any(s.get("node") == "tool_call" for s in spans)))
    return checks


async def run_batch(settings):
    source = dataset(settings.suite)
    content = json.dumps(source, ensure_ascii=False, sort_keys=True).encode()
    cases = [case for case in source["cases"] if not settings.case_id or case["id"] == settings.case_id]
    if not cases:
        if settings.case_id:
            raise KeyError(settings.case_id)
        raise ValueError('当前题集中没有用例。请先保存人工评审，再将问题加入回归集。')
    knowledge_start = knowledge_version(settings.knowledge_mode)
    rows = []
    with tempfile.TemporaryDirectory(prefix="courtwise-eval-") as folder:
        for index, case in enumerate(cases):
            rows.append(await evaluate_case(case, Path(folder) / f"{index}.sqlite3", settings))
    agent_files = ('agent.py', 'intent.py', 'understanding.py', 'providers.py', 'function_tools.py',
                   'evaluation.py', 'regression.py', 'models.py', 'tracing.py', 'coaching_workflow.py',
                   'conversation.py', 'chat_actions.py', 'personal_rules.py', 'record_details.py',
                   'demo.py', 'store.py', 'mcp_server.py', 'plan_limits.py')
    example_bytes = (DATA / 'intent_examples.json').read_bytes()
    version = digest(b''.join((SRC / 'backend' / 'app' / name).read_bytes() for name in agent_files) + example_bytes)
    knowledge_end = knowledge_version(settings.knowledge_mode)
    return {"id": uuid4().hex, "created_at": stamp(), "provider": settings.provider,
            "knowledge_mode": settings.knowledge_mode, "knowledge_version": knowledge_start,
            "knowledge_changed": knowledge_start != knowledge_end, "dataset_version": source["version"],
            "dataset_hash": digest(content), "agent_version": version, "case_count": len(rows),
            'suite': settings.suite, 'intent_examples_hash': digest(example_bytes),
            'source_counts': {kind: {'total': sum(row['source'] == kind for row in rows),
                'passed': sum(row['source'] == kind and row['passed'] for row in rows)} for kind in ('reviewed', 'baseline')},
            'models_used': sorted({row['run'].get('model') or 'unknown' for row in rows}),
            "passed_count": sum(row["passed"] for row in rows), "cases": rows}
