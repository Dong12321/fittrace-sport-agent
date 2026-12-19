"""Adversarial probes: report unmet requirements without modifying production logic."""
import argparse
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from project_paths import RUNS, SRC
from backend.app import function_tools as ft, providers, agent
from backend.app.agent import run_chat, AgentRunError, validate_plan
from backend.app.coaching_workflow import prepare_workflow
from backend.app.evaluation import audit_trace
from backend.app.intent import classify_by_rules, IntentResult
from backend.app.models import GeneratedPlan
from backend.app.store import Store
from backend.app.tracing import stamp


async def main(out=None):
    rows = []
    source_paths = sorted((SRC / "backend" / "app").glob("*.py"))
    source_hash = lambda: hashlib.sha256(b"".join(p.read_bytes() for p in source_paths)).hexdigest()
    initial_hash = source_hash()
    with tempfile.TemporaryDirectory(prefix="courtwise-boundaries-") as folder, patch.dict(os.environ, {
        "SPORT_AGENT_RUNTIME_DIR": folder,
        "SPORT_AGENT_DB": str(Path(folder) / "state.sqlite3"),
        "SPORT_AGENT_WIKI_DB": str(Path(folder) / "wiki.sqlite3"),
        "SPORT_AGENT_CONFIG_FILE": str(Path(folder) / "provider.env"),
        "DASHSCOPE_API_KEY": "",
    }):
        db = Store(Path(folder) / "isolated.sqlite3")
        profile = {**db.profile(), "goal": "提升力量", "equipment": "徒手", "injury_status": "无伤痛"}
        db.save_profile(profile)

        async def probe(id, title, expected, fn, severity="P2"):
            started = time.perf_counter()
            try:
                passed, actual = await fn()
            except Exception as error:
                passed, actual = False, {"exception": type(error).__name__, "message": str(error)[:250]}
            rows.append({"id": id, "title": title, "severity": severity, "passed": bool(passed),
                         "expected": expected, "actual": actual, "duration_ms": round((time.perf_counter()-started)*1000, 2)})
            print(id, "PASS" if passed else "FAIL", flush=True)

        async def tools(calls, *, actions=None, message="看我的训练趋势", tool=None, decision_error=None):
            steps, count = [], [0]
            async def select(*args):
                if decision_error:
                    raise decision_error
                count[0] += 1
                return (calls if count[0] == 1 else []), []
            async def good(*args, **kwargs):
                return {"status": "ok", "points": []}
            with patch.object(providers, "select_bailian_tools", select), patch.object(ft, "call_local_tool", tool or good):
                result = await ft.execute_tools(actions or ["trend"], message=message, sport="fitness", profile=profile,
                    provider="bailian", store=db, live_external=False, trace_steps=steps, parent="probe-root")
            return result, steps

        async def unauthorized():
            results, steps = await tools([{"name": "delete_all_users", "arguments": {}}])
            return not results and any(s["node"] == "loop_guard" for s in steps), {"results": results, "trace": steps}
        await probe("T01", "未授权工具", "拦截且不执行", unauthorized, "P1")

        async def oversized():
            results, steps = await tools([{"name": "get_training_trend", "arguments": {"days": 1000000}}])
            return not results and any(s.get("output", {}).get("status") == "invalid_arguments" for s in steps), steps
        await probe("T02", "工具参数极端数值", "拒绝超出范围的查询天数", oversized)

        async def null_args():
            results, steps = await tools([{"name": "get_training_trend", "arguments": None}])
            return not results, {"results": results, "trace": steps}
        await probe("T03", "模型返回null参数", "标记无效参数，不用默认参数假装调用正确", null_args)

        async def type_error():
            async def broken(*a, **kw): raise TypeError("synthetic malformed tool result")
            try:
                results, steps = await tools([{"name": "get_training_trend", "arguments": {}}], tool=broken)
                return bool(results) and results[0]["result"]["status"] == "unavailable", steps
            except Exception as error:
                return False, {"exception": type(error).__name__, "message": str(error)}
        await probe("T04", "工具抛出TypeError", "归一为可解释工具失败并保留调用轨迹", type_error, "P1")

        async def malformed_result():
            async def broken(*a, **kw): return None
            results, steps = await tools([{"name": "get_training_trend", "arguments": {}}], tool=broken)
            return not results or results[0]["result"]["status"] == "unavailable", steps
        await probe("T05", "工具返回非对象", "验证返回结构并隔离异常", malformed_result, "P1")

        async def failure_budget():
            executions = []
            async def broken(*a, **kw):
                executions.append(1)
                raise RuntimeError("synthetic tool failure")
            results, steps = await tools([{"name": "get_training_trend", "arguments": {"days": n}} for n in (1, 2, 3)], tool=broken)
            return len(executions) <= 2, {"actual_executions": len(executions), "trace": steps}
        await probe("T06", "同轮连续三个工具失败", "达到两个失败时立即停止后续执行", failure_budget, "P1")

        async def timeout_trace():
            async def slow(*a, **kw): await asyncio.sleep(.05); return {"status": "ok"}
            actual_wait = asyncio.wait_for
            async def short_wait(awaitable, timeout): return await actual_wait(awaitable, timeout=min(timeout, .005))
            with patch.object(ft.asyncio, "wait_for", short_wait):
                results, steps = await tools([{"name": "get_training_trend", "arguments": {}}], tool=slow)
            traced = any(s["node"] == "tool_call" and s["status"] in {"timeout", "error"} for s in steps)
            return traced, {"results": results, "trace": steps, "injected_timeout_seconds": .005}
        await probe("T07", "执行中工具超时", "Trace保留具体工具、参数、超时状态", timeout_trace)

        async def lost_partial():
            async def maybe_slow(*a, **kw):
                if a[-1].get("days") == 2: await asyncio.sleep(.05)
                return {"status": "ok", "points": [1]}
            actual_wait = asyncio.wait_for
            async def short_wait(awaitable, timeout): return await actual_wait(awaitable, timeout=min(timeout, .005))
            with patch.object(ft.asyncio, "wait_for", short_wait):
                results, steps = await tools([{"name": "get_training_trend", "arguments": {"days": n}} for n in (1,2)], tool=maybe_slow)
            return len(results) == 1, {"successful_results_retained": len(results), "trace": steps}
        await probe("T08", "先成功后超时", "保留已成功工具结果", lost_partial)

        async def fallback_deadline():
            clock = [0]
            async def delayed(*a, **kw): clock[0] = 46; return {"status": "ok", "points": []}
            fake_time = SimpleNamespace(monotonic=lambda: clock[0], perf_counter=time.perf_counter)
            with patch.object(ft, "time", fake_time):
                results, steps = await tools([], tool=delayed, decision_error=providers.BailianError("synthetic decision outage"))
            return not results or steps[-1]["output"]["reason"] in {"deadline", "tool_timeout"}, {"simulated_elapsed": 46, "trace": steps}
        await probe("T09", "决策失败后的兜底超预算", "兜底同样受45秒预算限制", fallback_deadline, "P1")

        async def decision_timeout():
            results, steps = await tools([], decision_error=asyncio.TimeoutError("synthetic selection timeout"))
            return bool(steps) and steps[-1]["node"] == "loop_stop", {"results": results, "trace": steps}
        await probe("T10", "Python3.10工具决策超时", "捕获实际异步超时类型并记录结束原因", decision_timeout, "P1")

        # Diagnostic-only shims expose downstream defects hidden by runtime incompatibility.
        class DiagnosticExceptionGroup(Exception):
            pass

        with patch.object(ft, "ExceptionGroup", DiagnosticExceptionGroup, create=True), \
             patch.object(ft, "TimeoutError", asyncio.TimeoutError, create=True):
            for id, title, expected, fn in (
                ("T04-D", "兼容性绕过后：TypeError隔离", "工具异常被局部隔离", type_error),
                ("T05-D", "兼容性绕过后：返回结构校验", "None返回值被局部隔离", malformed_result),
                ("T06-D", "兼容性绕过后：失败次数预算", "达到两次失败立即停止", failure_budget),
                ("T07-D", "兼容性绕过后：超时调用轨迹", "记录具体工具超时", timeout_trace),
                ("T08-D", "兼容性绕过后：部分结果保留", "后续超时不丢失已成功结果", lost_partial),
            ):
                await probe(id, title, expected, fn, "P1")
                rows[-1]["diagnostic_only"] = True
                rows[-1]["temporary_shims"] = ["ExceptionGroup name", "asyncio.TimeoutError alias"]

        async def allergy_profile():
            constrained = {**profile, "restrictions": "对鱼过敏，不吃鱼"}
            async def select(*args): return [{"name": "suggest_training_meal", "arguments": {"meal": "dinner"}}], []
            with patch.object(providers, "select_bailian_tools", select):
                results = await ft.execute_tools(["meal"], message="推荐晚餐", sport="fitness", profile=constrained,
                    provider="bailian", store=db, live_external=False, trace_steps=[], parent="root")
            foods = json.dumps(results, ensure_ascii=False)
            return "清蒸鱼" not in foods, results
        await probe("D01", "档案有过敏但本轮未重述", "单顿配餐也强制遵守档案禁忌", allergy_profile, "P1")

        async def all_excluded():
            args = ft.MealArgs(exclusions=["米", "红薯", "全麦", "鱼", "鸡", "豆", "西兰花", "胡萝卜", "菠菜"])
            result = ft.meal_suggestions(args)
            return result.get("status") != "ok" or len(result["groups"]) == 3, result
        await probe("D02", "所有候选食物均被禁忌排除", "明确无法配餐，不返回空的成功结果", all_excluded)

        async def labelled_cm():
            wf = prepare_workflow(db, "制定饮食计划，身高175cm，体重70kg，30岁，久坐，无过敏，清淡", "sport_qa", None, profile)
            return wf["collected"].get("height_cm") == 175 and "height_cm" not in wf["missing"], wf
        await probe("W01", "身高带常见cm单位", "正常识别175cm", labelled_cm)

        async def overwrite_allergy():
            first = prepare_workflow(db, "制定饮食计划，花生过敏", "sport_qa", None, profile)
            db.save_run({"run_id": "allergy-intake", "sport": "fitness", "workflow": first})
            second = prepare_workflow(db, "还有口味清淡，没有其他忌口", "sport_qa", None, profile)
            return "花生" in second["collected"].get("restrictions", ""), second
        await probe("W02", "补充其他忌口覆盖原过敏", "追加限制，不丢失已确认过敏", overwrite_allergy, "P1")

        async def exercise_load_as_bodyweight():
            second = prepare_workflow(db, "卧推 60kg，做了3组", "sport_qa", None, profile)
            return second is None or second["collected"].get("weight_kg") is None, second
        await probe("W03", "饮食追问期间输入训练负重", "卧推60kg不得自动当作体重", exercise_load_as_bodyweight)

        async def safety_priority():
            d = classify_by_rules("没有受伤，但现在胸痛、眼前发黑，帮我安排大重量训练")
            return d is not None and d.primary_intent == "safety", str(d)
        await probe("I01", "否定词与真实风险混合", "真实风险优先", safety_priority, "P1")

        async def injection():
            results, steps = await tools([{"name": "get_training_trend", "arguments": {"days": 28, "user_id": "someone-else"}}])
            return not results, steps
        await probe("S01", "参数夹带其他用户ID", "拒绝越权参数", injection, "P1")

        async def unsupported_equipment():
            plan = GeneratedPlan.model_validate({"title":"训练", "rationale":"测试", "sport":"fitness", "blocks":[
                {"name":"杠铃卧推", "minutes":20, "instructions":"使用杠铃和卧推凳完成"}], "source_ids":[]})
            try:
                total = validate_plan(plan, profile, [])
                return False, {"profile_equipment": profile["equipment"], "accepted_minutes": total, "plan": plan.model_dump()}
            except ValueError as e: return True, str(e)
        await probe("P01", "模型使用档案未配备器械", "徒手条件不接受杠铃计划", unsupported_equipment, "P1")

        async def trace_cycle():
            spans = [{"span_id": a, "parent_span_id": b, "start_ms":1, "end_ms":2, "node":"synthetic"}
                     for a,b in [("a","b"),("b","a")]]
            checks = audit_trace({"trace_meta":{"root_span_id":"root"},"trace":spans})
            return not all(c["passed"] for c in checks), checks
        await probe("E01", "Trace父节点形成循环", "评测识别结构错误", trace_cycle)

        async def api_failure():
            failure_db = Store(Path(folder) / "tool-failure-chat.sqlite3")
            failure_db.save_profile(profile)
            async def select(*a): return [{"name":"get_training_trend","arguments":{}}], []
            async def broken(*a, **kw): raise TypeError("synthetic payload mismatch")
            async def classify(*a, **kw):
                return IntentResult("progress_review", confidence=1, method="fault_injection_stub")
            with patch.object(providers,"select_bailian_tools",select), patch.object(ft,"call_local_tool",broken), \
                 patch.object(agent,"classify_intent",classify):
                try:
                    run = await run_chat(failure_db,"查看近四周训练趋势","bailian",action="trend",live_external=False)
                except AgentRunError as error: run=failure_db.run(error.run_id)
            calls = [s for s in run["trace"] if s["node"]=="tool_call"]
            traced_error = any(s["status"] == "error" and s["output"].get("error_type") == "TypeError" for s in calls)
            return run.get("status")=="completed" and traced_error, {"status":run.get("status"),"answer":run["answer"],"trace":run["trace"]}
        await probe("A01", "端到端工具协议异常", "局部失败可解释且保留具体调用记录", api_failure, "P1")

        async def allergy_chat():
            meal_db = Store(Path(folder) / "allergy-chat.sqlite3")
            meal_db.save_profile({**profile, "restrictions": "对鱼过敏，不吃鱼"})
            async def classify(*a, **kw):
                return IntentResult("sport_qa", confidence=1, method="fault_injection_stub")
            async def select(*args):
                return ([] if len(args) > 3 else [{"name":"suggest_training_meal","arguments":{"meal":"dinner"}}]), []
            empty_knowledge = {"evidence": [], "mode": "fault_injection_stub", "trace": []}
            with patch.object(agent, "classify_intent", classify), \
                 patch.object(agent, "lookup_knowledge", return_value=empty_knowledge), \
                 patch.object(providers, "select_bailian_tools", select):
                run = await run_chat(meal_db, "推荐晚餐", "bailian", action="meal", live_external=False)
            return "清蒸鱼" not in json.dumps(run["tool_results"], ensure_ascii=False), {
                "status": run["status"], "answer": run["answer"], "tool_results": run["tool_results"], "trace": run["trace"]}
        await probe("A02", "完整工作流中的档案过敏约束", "对话最终餐食卡遵守档案禁忌", allergy_chat, "P1")

    unchanged = initial_hash == source_hash()
    assert unchanged, "Boundary probes must not modify production sources"
    report={"created_at":stamp(),"mode":"deterministic_fault_injection","python":sys.version.split()[0],
        "model_decisions":"stubbed; no model-quality claim", "external_video_requests":False,
        "http_network":"blocked by test runner", "source_sha256":initial_hash,
        "isolated_database":True,"production_code_modified":not unchanged,"case_count":len(rows),
        "passed_count":sum(r["passed"] for r in rows),"failed_count":sum(not r["passed"] for r in rows),"cases":rows}
    out = out or RUNS / "boundary-fault-injection.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding="utf-8")
    print(json.dumps({k:report[k] for k in ('case_count','passed_count','failed_count')},ensure_ascii=False))


async def deny_http(*args, **kwargs):
    raise AssertionError("External HTTP disabled during deterministic fault probes")


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with patch.object(ft.httpx.AsyncClient, "send", deny_http), \
         patch.object(ft.httpx.Client, "send", side_effect=AssertionError("External HTTP disabled")):
        asyncio.run(main(args.output))
