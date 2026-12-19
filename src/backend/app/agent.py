import inspect
import re
import time
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from .demo import generate_demo
from .intent import IntentResult, classify_by_rules, classify_intent, requests_training_write
from .function_tools import execute_tools, requested_actions
from .tracing import attempt_spans, complete_span, trace
from .mcp_client import read_context
from .models import GeneratedResult
from .plan_limits import PlanLimitError, check_block, equipment_set
from .providers import BailianError, capture_usage
from .store import Store
from .coaching_workflow import pending_workflow, prepare_workflow
from .understanding import understand_request, clarification


class AgentState(TypedDict, total=False):
    teaching_topic: str | None
    draft_help: bool
    request_understanding: dict
    context_snapshot: dict
    workflow: dict | None
    effective_message: str
    message: str
    provider: str
    run_id: str
    intent: str
    sport: str
    knowledge_mode: str
    tool_action: dict
    action: str | None
    live_external: bool
    task_trace: dict
    tool_results: list
    actions: list
    span_id: str
    substeps: list
    secondary_intents: list
    profile: dict
    active_plan: dict | None
    sessions: list
    evidence: list
    trace: list
    retrieval_query: str
    generated: dict
    model: str
    provider_attempts: list
    draft_plan: dict | None


class AgentRunError(RuntimeError):
    def __init__(self, run_id, message, status_code=502, *, failed_run=None):
        self.run_id = run_id
        self.failed_run = failed_run
        self.public_message = message
        self.status_code = status_code
        super().__init__(message)


def classify(message):
    """Compatibility preview for old callers; the graph uses the async cascade."""
    decision = classify_by_rules(message)
    return decision.primary_intent if decision else "sport_qa"


def validate_plan(plan, profile, evidence):
    if plan.sport != profile["sport"]:
        raise ValueError("生成计划的运动项目与档案不一致。")
    total = sum(b.minutes for b in plan.blocks)
    if total > profile["available_minutes"]:
        raise PlanLimitError("生成计划超出可用时间，未保存计划。")
    for block in plan.blocks:
        check_block(block.model_dump(), profile)
    if not set(plan.source_ids).issubset({item["id"] for item in evidence}):
        raise ValueError("计划引用了本次检索之外的来源，未保存草稿。")
    return total


def lookup_knowledge(query, sport, mode, *, verified_topic=None):
    if mode == "wiki":
        from wiki import retrieve
    else:
        from rag import retrieve
    return retrieve(query, sport, top_k=5, verified_topic=verified_topic)


def teaching_topic(state, prior_question):
    if state["intent"] != "sport_qa" or state.get("workflow") or requested_actions(state["message"], state.get("action"), state["intent"]):
        return None
    topic = state["request_understanding"].get("topic")
    if prior_question and (not topic or re.search(r"那个|它的|刚才|上面", topic)):
        topic = understand_request(prior_question, state["sport"]).get("topic")
    if topic and re.search(r"反手(?:头顶)?\s*" + re.escape(topic), state["message"]):
        return "反手" + topic
    return topic


_QUANTITY = r"[\d一二两三四五六七八九十百半]+(?:[.．]\d+)?\s*"
_TRAINING_QUANTITY = re.compile(
    rf"(?:做|打|完成|进行|练(?:习)?)\s*{_QUANTITY}(?:组|轮)"
    rf"|每\s*(?:组|轮)\s*{_QUANTITY}(?:次|个|拍)"
    rf"|{_QUANTITY}(?:组|轮).{{0,6}}{_QUANTITY}(?:次|个|拍)"
    rf"|{_QUANTITY}(?:kg|公斤|千克|磅|lbs?)"
    rf"|(?:练(?:习)?|训练)\s*{_QUANTITY}分钟"
    rf"|休息\s*{_QUANTITY}(?:秒|分钟)"
    rf"|{_QUANTITY}[%％]\s*(?:1\s*RM|最大重量)",
    re.IGNORECASE,
)


def source_brief(evidence):
    if not evidence:
        return {"answer": "资料库暂时没有能核对到原文的相关教学资料。你可以让我帮你找这个动作的示范视频。", "plan": None}
    first = evidence[0]["text"]
    paragraph = next((line.strip() for line in first.splitlines() if line.strip() and not line.startswith("#")), "")
    return {"answer": paragraph, "plan": None}


def tool_answer(results):
    replies = {
        "get_training_trend": "训练趋势已整理，见下方数据卡。",
        "search_tutorial_videos": "可以从下方查看教学视频或打开对应的搜索页。",
        "suggest_training_meal": "下方是一顿训练餐的搭配示例，可以按口味和可用食材替换。",
    }
    descriptions = []
    for item in results:
        status = item["result"].get("status")
        if item["name"] == "get_training_trend":
            if status == "empty":
                descriptions.append("这段时间没有符合条件的训练记录。")
                continue
            if status == "ambiguous":
                descriptions.append("我找到了几个名称相近的动作。请告诉我你想看的具体动作。")
                continue
        if status == "unavailable" and item["name"] != "search_tutorial_videos":
            descriptions.append("暂时无法读取工具结果，请稍后再试。")
            continue
        if item["name"] == "suggest_training_meal" and status == "no_valid_options":
            descriptions.append(item["result"]["message"])
            continue
        if item["name"] in replies:
            descriptions.append(replies[item["name"]])
    return {"answer": "\n\n".join(descriptions) or "我还需要更明确的动作、时间范围或饮食要求。", "plan": None}


def conversation_runs(store, sport, mode):
    return [run for run in store.runs() if run.get("sport") == sport
            and run.get("knowledge_mode", "rag") == mode and run.get("status") != "failed"]


class GraphContext(TypedDict):
    store: Store


def build_graph():
    def understand_node(s):
        store = s["store"]
        started = time.perf_counter()
        history = conversation_runs(store, s['sport'], s['knowledge_mode'])
        previous = history[0].get('request_understanding') if history else None
        frame = understand_request(s['message'], s['sport'], previous)
        turns = [{k: run[k] for k in ('message', 'answer', 'sport', 'intent', 'status', 'knowledge_mode', 'workflow', 'request_understanding') if k in run}
                 for run in reversed(history[:6])]
        return {'request_understanding': frame, 'context_snapshot': {'profile': store.profile(), 'history': turns},
                'trace': [trace('understand', started, '保留已知技术目标，区分学习、计划与待澄清任务',
                                input={'original_query': s['message']}, output=frame)]}

    async def intent_node(s):
        store = s["store"]
        started = time.perf_counter()
        rule = classify_by_rules(s["message"])
        preview = prepare_workflow(store, s["message"], rule.primary_intent if rule else "sport_qa", s.get("action"), store.profile(), request=s['request_understanding'], knowledge_mode=s['knowledge_mode'])
        if preview and preview.get("resumed") and rule is None:
            decision = IntentResult("plan_create" if preview["kind"] == "training" else "sport_qa", confidence=1, method="workflow_resume")
        elif rule is None and re.search(r"刚才|上面|那个动作|它的", s["message"]) and re.search(r"解释|说明|讲解|展开|为什么|怎么|要领|建议", s["message"]) and conversation_runs(store, s["sport"], s["knowledge_mode"]):
            decision = IntentResult("sport_qa", confidence=1, method="context_followup",
                                    matched_id=conversation_runs(store, s["sport"], s["knowledge_mode"])[0]["run_id"])
        elif rule is None and s['request_understanding'].get('topic') and s['request_understanding']['task'] in {'knowledge', 'plan'}:
            decision = IntentResult('sport_qa' if s['request_understanding']['task'] == 'knowledge' else 'plan_create', confidence=0.9, method='request_context')
        else:
            decision = await classify_intent(s["message"], {"sport": s["sport"]}, allow_remote=s["provider"] == "bailian")
        intent = decision.primary_intent
        draft_help = decision.method == "rules-v2" and decision.matched_id == "rule:cancel_help"
        shortcut = s.get("action")
        learning = s["request_understanding"]["task"] == "knowledge"
        if learning and shortcut == "plan":
            shortcut = None
        if not draft_help and intent not in {"safety", "cancel_draft", "training_record"}:
            if learning and intent in {"plan_create", "plan_adjust"}:
                intent = "sport_qa"
            intent = {"plan": "plan_create", "trend": "progress_review",
                      "video": "sport_qa", "meal": "sport_qa"}.get(shortcut, intent)
        requested = [] if draft_help else requested_actions(s["message"], shortcut, intent)
        if intent == "clarify" and requested:
            intent = "progress_review" if requested == ["trend"] else "sport_qa"
        output = {**decision.trace_metadata(), "routed_intent": intent, "shortcut": s.get("action"),
                  "requested_actions": requested}
        return {"intent": intent, "draft_help": draft_help, "action": shortcut,
                "secondary_intents": [item for item in decision.secondary_intents if item != intent],
                "trace": s.get('trace', []) + [trace("intent", started, f"识别任务：{intent}（{decision.method}）",
                                input={"original_query": s["message"]}, output=output)]}

    async def context_node(s):
        store = s["store"]
        started = time.perf_counter()
        context = await read_context(str(store.path), store.user_id, s["sport"], s["substeps"], s["span_id"])
        context["sessions"] = [x for x in context["sessions"] if x["sport"] == context["profile"]["sport"]]
        return {**context, 'context_snapshot': {**s['context_snapshot'], **context}, "trace": s["trace"] + [trace("mcp_context", started, "通过本地 MCP stdio 读取档案、已确认计划和真实训练记录", output={"transport": "stdio", "tools": ["get_profile", "get_training_history", "get_current_plan"], "session_count": len(context["sessions"])})]}

    def rewrite_node(s):
        store = s["store"]
        started = time.perf_counter()
        # Intake already merged all turns. Parsing only the last message here can undo a correction.
        profile = s["profile"]
        original = s["message"]
        prior_question = None
        if re.search(r"刚才|上面|那个动作|它的", original):
            prior = next(iter(conversation_runs(store, profile["sport"], s["knowledge_mode"])), None)
            prior_question = prior["message"][:160] if prior else None
        query = f"{prior_question} {original}" if prior_question and len(prior_question) + len(original) < 4000 else original
        frame = s['request_understanding']
        if frame.get('topic') and frame['topic'] not in query:
            query = (frame['topic'] + ' ' + query)[:4000]
        constraints = {key: profile[key] for key in ("sport", "available_minutes", "has_partner", "has_court", "equipment")}
        return {"profile": profile, "retrieval_query": query, "teaching_topic": teaching_topic(s, prior_question), "trace": s["trace"] + [
            trace("rewrite", started, "保留原问，引用前文时补充可定位的上一条专项问题",
                  input={"original_query": original}, output={"retrieval_query": query,
                  "constraints": constraints, "prior_question": prior_question})]}

    def draft_help_node(s):
        # Product controls are local facts. Don't ask a sports knowledge base to infer them.
        answer = ("如果还在补充训练条件，回复“取消本次计划”即可停止。"
                  "已经看到草稿时，不点击“确认采用这份计划”（小程序为“采用这份计划”），草稿就不会生效。"
                  "你也可以回复“别采用这份安排”。这不会删除历史草稿或撤销已生效的计划。")
        return {"generated": {"answer": answer, "plan": None}, "evidence": [], "draft_plan": None,
                "model": "product_help", "trace": s["trace"] + [trace("draft_help", None, "说明如何不采用草稿，未执行操作")]}

    def workflow_node(s):
        store = s["store"]
        started = time.perf_counter()
        workflow = prepare_workflow(store, s["message"], s["intent"], s.get("action"), s["profile"], request=s['request_understanding'], knowledge_mode=s['knowledge_mode'])
        if not workflow:
            return {"workflow": None, "effective_message": s["message"], "trace": s["trace"] + [trace("workflow", started, "当前任务不需要收集计划条件", status="skipped")]}
        if workflow["status"] == "cancelled":
            return {"workflow": workflow, "intent": "cancel_draft", "action": None,
                    "trace": s["trace"] + [trace("workflow", started, "已停止收集条件", output=workflow)]}
        waiting = workflow["status"] != "ready"
        nutrition = workflow["kind"] == "nutrition"
        return {"workflow": workflow, "profile": {**s["profile"], **workflow["profile_overlay"]},
                "intent": "sport_qa" if nutrition else workflow.get("plan_intent", "plan_create"),
                "action": "meal" if nutrition else "plan",
                "effective_message": workflow["effective_message"],
                "trace": s["trace"] + [trace("workflow", started, "等待补充条件" if waiting else "计划条件已核对",
                    status="pending" if waiting else "ok", output=workflow)]}

    def intake_reply(s):
        summary = "已取消本次任务，不生成计划" if s["workflow"]["status"] == "cancelled" else "先确认缺失信息，本轮不生成计划"
        return {"generated": {"answer": s["workflow"]["answer"], "plan": None}, "evidence": [],
                "draft_plan": None, "model": "workflow_intake", "trace": s["trace"] + [trace("intake_reply", None, summary)]}

    async def retrieve_node(s):
        started = time.perf_counter()
        query, sport, mode = s["retrieval_query"], s["profile"]["sport"], s["knowledge_mode"]
        topic = s.get("teaching_topic")
        embedding = None
        if mode == "rag" and s["provider"] == "bailian" and s["live_external"]:
            from .providers import rag_embedder
            try:
                embedding = rag_embedder()
            except (BailianError, OSError, ValueError):
                pass
        if embedding:
            from rag.retrieval import retrieve_async
            result = await retrieve_async(query, sport, top_k=5, verified_topic=topic, **embedding)
        else:
            result = lookup_knowledge(query, sport, mode, verified_topic=topic)
        selected = [{"id": item["id"], "title": item["title"], "score": item["score"],
                     "revision": item.get("revision"),
                     **({"via_link_from": item["via_link_from"]} if "via_link_from" in item else {})}
                    for item in result["evidence"]]
        end_ms = time.time() * 1000
        stages = result.get("trace", [])
        for remaining in range(len(stages)):
            stage = stages[remaining]
            later_ms = sum(item["duration_ms"] for item in stages[remaining + 1:])
            s["substeps"].append(complete_span(stage, parent_span_id=s["span_id"], end_ms=end_ms - later_ms))
        node = "wiki_lookup" if mode == "wiki" else "retrieve_context"
        diagnostics = stages[0].get("output", {}) if stages else {}
        step = trace(node, started, f"组装 {len(selected)} 条参考资料",
                     input={"query": query, "sport": sport},
                     output={"mode": result["mode"], "source_checked_topic": topic, "results": selected,
                             **{key: diagnostics[key] for key in ("dense_mode", "direct_count", "linked_count") if key in diagnostics}})
        return {"evidence": result["evidence"], "trace": s["trace"] + [step]}

    def skip_retrieval(s):
        return {"evidence": [], "trace": s["trace"] + [trace("retrieve", None, "该任务无需专项资料检索", status="skipped")]}

    async def tools_node(s):
        store = s["store"]
        started = time.perf_counter()
        message = s.get("effective_message", s["message"])
        if s.get("workflow"):
            import json
            message += "\n已核对条件：" + json.dumps(s["workflow"]["collected"], ensure_ascii=False)
        actions = requested_actions(message, s.get("action"), s["intent"])
        if s.get("workflow") and s["workflow"]["status"] == "ready":
            actions = list(dict.fromkeys(["info", "constraints", *actions]))
        if not actions:
            return {"trace": s["trace"] + [trace("tools", started, "当前任务不需要业务工具", status="skipped")]}
        workflow = s.get("workflow")
        if "meal" in actions and not workflow:
            workflow = pending_workflow(store, s["sport"], s["knowledge_mode"])
        results = await execute_tools(actions, message=message, sport=s["sport"], profile=s["profile"], workflow=workflow,
                                      provider=s["provider"], store=store, live_external=s["live_external"],
                                      trace_steps=s["substeps"], parent=s["span_id"])
        return {"tool_results": results, "actions": actions,
                "trace": s["trace"] + [trace("tools", started, "业务工具处理完成",
                                           output={"requested": actions, "returned": [item["name"] for item in results]})]}

    async def generate_node(s):
        store = s["store"]
        started = time.perf_counter()
        payload = {k: s.get(k) for k in ("message", "intent", "secondary_intents", "profile", "active_plan", "sessions", "evidence")}
        payload["workflow"] = s.get("workflow")
        payload['request_understanding'] = s.get('request_understanding')
        payload["message"] = s.get("effective_message", s["message"])
        if payload["active_plan"] and payload["active_plan"]["sport"] != s["profile"]["sport"]:
            payload["active_plan"] = None
        payload["history"] = [{"message": run["message"], "answer": run["answer"]}
                              for run in reversed(conversation_runs(store, s["sport"], s["knowledge_mode"]))][-6:]
        if s.get("tool_results"):
            payload["tool_results"] = s["tool_results"]
        topic = s.get("teaching_topic")
        if topic:
            profile = s["profile"]
            payload = {
                "message": s["message"], "intent": s["intent"],
                "topic": topic, "evidence": s["evidence"],
                "profile": {key: profile[key] for key in ("sport", "has_court", "has_partner", "level", "equipment")},
                "answer_style": "teaching",
            }
        utility = s.get("actions") and "plan" not in s["actions"] and (
            s.get("action") or "趋势" in s["message"] or any(tag in s["actions"] for tag in ("meal", "video"))
        )
        utility = bool(utility) and (s.get("workflow") or {}).get("kind") != "nutrition"
        if s['intent'] == 'clarify' and s['request_understanding'].get('topic'):
            result, method = {'answer': clarification(s['request_understanding']), 'plan': None}, 'contextual_clarification'
        elif utility:
            result, method = tool_answer(s.get("tool_results", [])), "tool_result"
        elif topic and not s["evidence"]:
            result, method = source_brief([]), "no_checked_source"
        elif topic and s["provider"] == "demo":
            result, method = source_brief(s["evidence"]), "demo"
        elif s["provider"] == "bailian" and s["intent"] not in ("safety", "cancel_draft", "training_record", "clarify"):
            from .providers import generate_bailian
            result = await generate_bailian(payload)
            if result.get("plan") and s["intent"] in ("plan_create", "plan_adjust"):
                try:
                    checked = GeneratedResult.model_validate({k: v for k, v in result.items() if k != "_provider"})
                    validate_plan(checked.plan, s["profile"], s["evidence"])
                except ValueError as error:
                    repair_started = time.perf_counter()
                    prior_attempts = result.get("_provider", {}).get("attempts", [])
                    result = await generate_bailian({**payload, "validation_feedback": str(error),
                        "repair_instruction": "上次草稿未通过校验。仅修正一次；严格满足时间总和、器材、专项和引用约束。"})
                    if result.get("_provider"):
                        result["_provider"]["attempts"] = prior_attempts + result["_provider"].get("attempts", [])
                    s["substeps"].append(trace("generation_repair", repair_started, "向模型反馈校验错误，执行一次修正", parent_span_id=s["span_id"],
                        output={"reason": str(error), "max_repairs": 1}))
            method = "bailian"
        elif s["provider"] == "codex" and s["intent"] not in ("safety", "cancel_draft", "training_record", "clarify"):
            from .providers import generate_codex
            result = await generate_codex(payload)
            method = "codex"
        else:
            result = generate_demo(payload)
            method = "demo" if s["provider"] == "demo" else "deterministic_guard"
        metadata = result.pop("_provider", {})
        if topic and s["evidence"] and method in {"bailian", "codex"}:
            answer = result["answer"].strip()
            if not answer or len(answer) > 500 or _TRAINING_QUANTITY.search(answer) or result.get("plan"):
                result = source_brief(s["evidence"])
                s["substeps"].append(trace("teaching_fallback", None, "教学回答偏离篇幅或训练参数约束，返回已核对资料要点",
                                            parent_span_id=s["span_id"]))
        if utility:
            selection = next((step["output"] for step in reversed(s["trace"]) if step["node"] == "tool_select"), {})
            chosen = next((a for a in selection.get("attempts", []) if a["status"] == "ok"), {})
            metadata["model"] = chosen.get("model", method)
        attempts = metadata.get("attempts", [])
        s["substeps"].extend(attempt_spans(attempts, s["span_id"]))
        if "training_record" in s.get("secondary_intents", []):
            action = "调整计划" if s["intent"] == "plan_adjust" else "制定计划"
            result = dict(result, answer=f"已识别两项任务：{action}，以及记录训练。下方是计划结果；训练记录尚未保存，请使用训练记录表确认实际时长和难度。\n\n" + result["answer"])
        return {"generated": result, "model":metadata.get("model",method), "provider_attempts":metadata.get("attempts",[]), "trace": s["trace"] + [trace("generate", started, "生成结果；尚未生效或写入训练记录", output={"method": method, "model":metadata.get("model",method), "attempts":attempts, "usage": metadata.get("usage", {}), "has_plan": bool(result.get("plan")),
                                                                                                      "answer_preview": result.get("answer", "")[:800]})]}

    def validate_node(s):
        started = time.perf_counter()
        result = GeneratedResult.model_validate(s["generated"])
        draft = None
        if result.plan:
            if s["intent"] not in ("plan_create", "plan_adjust"):
                raise ValueError("该任务不允许生成计划，已阻止保存。")
            try:
                total = validate_plan(result.plan, s["profile"], s["evidence"])
            except PlanLimitError as exc:
                # A failed proposal (including an already retried remote proposal) is
                # not a usable draft. Suppress its text as well as the write.
                answer = f"{exc} 当前生效计划和档案均未改变。可以重新拟定一份符合本次条件的计划。"
                return {"generated": {"answer": answer, "plan": None}, "draft_plan": None,
                        "workflow": {**(s.get("workflow") or {}), "status": "blocked"},
                        "trace": s["trace"] + [trace("validate", started, "已拦截条件冲突的计划", status="error",
                            output={"valid": False, "reason": str(exc), "draft_id": None})]}
            base = s["active_plan"]["version"] if s["active_plan"] else 0
            # A one-off exception must originate in the user's intake, never the model.
            saved = s["context_snapshot"]["profile"]
            sources = (s.get("workflow") or {}).get("sources", {})
            temporary = [key for key in ("has_court", "has_partner")
                         if sources.get(key) == "user_message" and s["profile"][key] and not saved[key]]
            extra = set()
            if sources.get("equipment") == "user_message":
                extra = equipment_set(s["profile"]["equipment"]) - equipment_set(saved["equipment"])
            longer = (sources.get("available_minutes") == "user_message"
                      and s["profile"]["available_minutes"] > saved["available_minutes"])
            draft = s["store"].save_draft(dict(result.plan.model_dump(), total_minutes=total),
                                          base, s["profile"], temporary_availability=temporary,
                                          temporary_equipment=extra, temporary_minutes=longer,
                                          revision_of=(s.get("workflow") or {}).get("revision_of"))
            if draft.get("revision_of"):
                result.answer += "\n已更新待确认草稿，上一版不再可用。请核对新版后再确认。"
            changes = []
            for key, label in (("has_court", "场地"), ("has_partner", "搭档")):
                if s["profile"][key] != saved[key]:
                    changes.append(("有" if s["profile"][key] else "无") + label)
            if s["profile"]["equipment"] != saved["equipment"]:
                changes.append("器材为" + s["profile"]["equipment"])
            if s["profile"]["available_minutes"] != saved["available_minutes"]:
                changes.append(f"可用时间为{s['profile']['available_minutes']}分钟")
            if changes:
                result.answer += f"\n本次按{'、'.join(changes)}拟定，确认后只对这份计划生效，不更改长期档案。"
        return {"generated": result.model_dump(), "draft_plan": draft, "trace": s["trace"] + [trace("validate", started, "通过结构、时长、项目、条件与引用校验；草稿需另行确认", output={"valid": True, "draft_id": draft["id"] if draft else None})]}

    def guarded(name, fn):
        async def run(s, runtime: Runtime[GraphContext]):
            started = time.perf_counter()
            local = {**s, "store": runtime.context["store"], "span_id": uuid4().hex, "substeps": []}
            parent = s["task_trace"]["root_span_id"]
            try:
                value = fn(local)
                result = await value if inspect.isawaitable(value) else value
                before = s.get("trace", [])
                added = result.get("trace", [])[len(before):]
                if added:
                    step = {**added[0], "span_id": local["span_id"], "parent_span_id": parent}
                    result["trace"] = before + [step, *local["substeps"], *added[1:]]
                return result
            except Exception as exc:
                message = {
                    "context": "读取本地 MCP 业务资料失败，请检查服务和依赖。",
                    "retrieve": "资料检索失败，请检查本地知识库和检索依赖。",
                    "generate": "生成失败，请检查模型配置、额度和网络；没有自动回退演示模式。",
                    "validate": "生成结果未通过结构或训练条件校验，没有确认计划。",
                    "rewrite": "输入条件无法用于本地计划，请使用 5–180 分钟的明确时长。",
                }.get(name, "本次任务执行失败，请查看轨迹后重试。")
                if hasattr(exc,"attempts"):
                    message=str(exc)
                attempts = getattr(exc, "attempts", [])
                step = trace(name, started, message, status="error", parent_span_id=parent,
                             span_id=local["span_id"], output={"error_type": type(exc).__name__, "attempts": attempts,
                                                 "reason": str(exc) if name in {"validate", "rewrite"} and type(exc) is ValueError else None})
                failed_trace = s.get("trace", []) + [step, *local["substeps"], *attempt_spans(attempts, local["span_id"])]
                failed_run = {"run_id": s["run_id"], "message": s["message"], "answer": message,
                                "intent": s.get("intent", "unknown"), "draft_plan": None,
                                "evidence": s.get("evidence", []), "trace": failed_trace,
                                "trace_meta": s["task_trace"], "provider": s["provider"], "sport": s["sport"],
                                "workflow": s.get("workflow"), "tool_results": s.get("tool_results", []), "model": s.get("model"),
                                'request_understanding': s.get('request_understanding'), 'context_snapshot': s.get('context_snapshot'),
                                "knowledge_mode": s["knowledge_mode"], "status": "failed"}
                raise AgentRunError(s["run_id"], message, 422 if name == "rewrite" else 502, failed_run=failed_run) from exc
        return run

    def pause_for_tool(s):
        started = time.perf_counter()
        match = re.search(r"(?<!\d)(\d{1,3})\s*分钟", s["message"])
        minutes = int(match[1]) if match and 1 <= int(match[1]) <= 600 else None
        action = {"name": "record_training_session", "status": "pending", "minutes": minutes, "sport": s["sport"]}
        return {"tool_action": action, "trace": s["trace"] + [{**trace("tool_interrupt", started, "等待用户核对并确认写入训练记录", output=action), "status": "pending"}]}

    graph = StateGraph(AgentState, context_schema=GraphContext)
    for name, fn in (("intent", intent_node), ("context", context_node), ("workflow", workflow_node), ("intake_reply", intake_reply), ("rewrite", rewrite_node), ("retrieve", retrieve_node), ("skip_retrieval", skip_retrieval), ("tools", tools_node), ("generate", generate_node), ("validate", validate_node)):
        graph.add_node(name, guarded(name, fn))
    graph.add_node('understand', guarded('understand', understand_node))
    graph.add_node("explain_draft", guarded("draft_help", draft_help_node))
    graph.add_edge(START, 'understand')
    graph.add_edge('understand', 'intent')
    graph.add_node("pause_for_tool", guarded("pause_for_tool", pause_for_tool))
    graph.add_conditional_edges("intent", lambda s: "pause_for_tool" if s["intent"] == "training_record" and requests_training_write(s["message"]) else "context", ["pause_for_tool", "context"])
    graph.add_edge("pause_for_tool", END)
    graph.add_conditional_edges("context", lambda s: "explain_draft" if s.get("draft_help") else "workflow",
                                ["explain_draft", "workflow"])
    graph.add_edge("explain_draft", END)
    graph.add_conditional_edges("workflow", lambda s: "intake_reply" if s.get("workflow") and s["workflow"]["status"] != "ready" else "rewrite", ["intake_reply", "rewrite"])
    graph.add_edge("intake_reply", END)
    graph.add_conditional_edges("rewrite", lambda s: "retrieve" if s["intent"] in ("sport_qa", "plan_create", "plan_adjust") else "skip_retrieval", ["retrieve", "skip_retrieval"])
    graph.add_edge("retrieve", "tools")
    graph.add_edge("skip_retrieval", "tools")
    graph.add_edge("tools", "generate")
    graph.add_edge("generate", "validate")
    graph.add_edge("validate", END)
    return graph.compile()


_GRAPH = build_graph()


async def run_chat(store, message, provider, knowledge_mode="rag", *, action=None, live_external=None):
    started = time.perf_counter()
    run_id = str(uuid4())
    task_trace = {"trace_id": run_id, "root_span_id": uuid4().hex, "start_ms": time.time() * 1000, "version": 2}

    def persist(run, usage):
        task_trace["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
        return store.save_run(run, usage_entries=[{**entry, "run_id": run_id} for entry in usage])

    with capture_usage() as usage:
        try:
            result = await _GRAPH.ainvoke(
                {"message": message, "provider": provider, "knowledge_mode": knowledge_mode, "run_id": run_id,
                 "sport": store.profile()["sport"], "task_trace": task_trace, "action": action,
                 "live_external": provider == "bailian" if live_external is None else live_external},
                {"recursion_limit": 20}, context={"store": store})
        except AgentRunError as error:
            persist(error.failed_run, usage)
            raise
    if result.get("tool_action"):
        return persist({"run_id": result["run_id"], "message": message, "answer": "请核对训练时长和难度，确认后我会保存这次训练。", "intent": result["intent"], "secondary_intents": result["secondary_intents"], "provider": provider, "sport": result["sport"], "status": "waiting_tool", "tool_action": result["tool_action"], "trace": result["trace"], "trace_meta": task_trace, "knowledge_mode": knowledge_mode, "evidence": [], "draft_plan": None, 'request_understanding': result.get('request_understanding'), 'context_snapshot': result.get('context_snapshot')}, usage)
    response = {"run_id": result["run_id"], "message": message, "answer": result["generated"]["answer"], "intent": result["intent"], "secondary_intents": result.get("secondary_intents", []), "draft_plan": result.get("draft_plan"), "evidence": result["evidence"], "trace": result["trace"] + [trace("persist", None, "提交本次运行记录", parent_span_id=task_trace["root_span_id"])],
                "status": (result.get("workflow") or {}).get("status", "completed"), "workflow": result.get("workflow"), "trace_meta": task_trace, "tool_results": result.get("tool_results", []), "provider": provider, "sport":result["profile"]["sport"], "model":result.get("model"), "provider_attempts":result.get("provider_attempts",[])}
    return persist({**response, "knowledge_mode": knowledge_mode, 'request_understanding': result.get('request_understanding'), 'context_snapshot': result.get('context_snapshot')}, usage)
