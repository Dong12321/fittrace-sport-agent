"""Read-only function tools exposed to the model. Identity stays on the server."""
import html
import asyncio
import json
import math
import re
import time
from urllib.parse import urlencode

import httpx
from pydantic import Field, ValidationError
from typing import Literal

from .mcp_client import call_local_tool
from .models import StrictModel
from .tracing import attempt_spans, trace

SPORTS = {"fitness": "健身", "badminton": "羽毛球", "basketball": "篮球"}
TOPICS = {
    "fitness": ("杠铃卧推", "哑铃卧推", "卧推", "徒手深蹲", "深蹲", "硬拉", "坐姿推胸", "划船", "引体向上",
                "跪姿俯卧撑", "俯卧撑", "肩推", "箭步蹲", "弹力带", "平板支撑", "臀桥", "力量训练"),
    "badminton": ("后场步法", "后场移动", "高远球", "杀球", "吊球", "反手低发球", "发球", "握拍",
                  "步法", "网前球", "挑球", "反手", "正手", "羽毛球基础"),
    "basketball": ("投篮", "变向运球", "原地运球", "运球", "控球", "上篮", "罚球", "传球", "防守",
                   "三分球", "步法", "急停", "中枢脚", "篮球基础"),
}
MEAL_SOURCE = "https://www.nhc.gov.cn/xcs/c100122/202206/d4941efa5d6544e2abac68127c3238c0.shtml"


class TrendArgs(StrictModel):
    days: int = Field(default=28, ge=1, le=365, strict=True)
    exercise: str = Field(default="", max_length=80)


class VideoArgs(StrictModel):
    topic: str = Field(min_length=1, max_length=80)


class MealArgs(StrictModel):
    meal: Literal["breakfast", "lunch", "dinner"] = "dinner"
    vegetarian: bool = False
    exclusions: list[str] = Field(default_factory=list, max_length=10)
    preferred: list[str] = Field(default_factory=list, max_length=6)


class PlanArgs(StrictModel):
    pass


TOOLS = {
    "collect_user_information": (PlanArgs, "读取本次已核实的本人档案与计划条件；缺失项保持空，不推测。"),
    "check_training_constraints": (PlanArgs, "检查本次训练条件、伤痛与时间，返回生成建议必须遵守的边界。"),
    "get_training_trend": (TrendArgs, "读取本人当前专项的真实训练趋势。只有在用户要求复盘或查询个人成绩时调用。"),
    "search_tutorial_videos": (VideoArgs, "查找用户明确想看的教学视频。topic 仅填写动作或技术名，如卧推或后场步法。"),
    "suggest_training_meal": (MealArgs, "为用户搭配一顿普通训练餐。识别餐次、素食和明确说过的忌口。"),
    "prepare_training_plan": (PlanArgs, "读取本次已校验的训练时间、场地、器材和搭档条件，用来准备训练计划草稿。"),
}
ACTIONS = {
    "info": "collect_user_information", "constraints": "check_training_constraints",
    "trend": "get_training_trend", "video": "search_tutorial_videos",
    "meal": "suggest_training_meal", "plan": "prepare_training_plan",
}


def requested_actions(message, action, intent):
    if intent in {"safety", "cancel_draft", "training_record"}:
        return []
    actions = [action] if action else []
    if re.search(r"视频|教学片|动作示范链接", message) and not re.search(r"(?:别|不(?:要|用|想看)).{0,5}视频", message):
        actions.append("video")
    if re.search(r"吃什么|怎么吃|(?:搭配|推荐).{0,8}(?:晚餐|午餐|早餐|训练餐|饮食)|(?:晚餐|午餐|早餐|饮食|训练餐).{0,8}(?:搭配|推荐|安排|菜单|方案)|食谱|配餐", message):
        actions.append("meal")
    if intent == "progress_review" or re.search(r"(?:我|近[一二两三四五六七八九十\d]).{0,20}(?:进步|趋势|训练数据|训练表现)", message):
        actions.append("trend")
    if intent in {"plan_create", "plan_adjust"}:
        actions.append("plan")
    return list(dict.fromkeys(actions))


def schemas(actions):
    return [{"type": "function", "function": {"name": name, "description": TOOLS[name][1],
             "parameters": TOOLS[name][0].model_json_schema()}} for action in actions if (name := ACTIONS[action])]


def requested_days(message):
    if re.search("半个?月", message):
        return 15
    match = re.search(r"([0-9]{1,3}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])\s*(天|日|周|星期|个月|月)", message)
    if not match:
        return 28
    digits = " 一二三四五六七八九"
    value = match[1].replace("两", "二")
    if "十" in value:
        left, right = value.split("十")
        count = (digits.index(left) or 1) * 10 + digits.index(right)
    else:
        count = int(value) if value.isascii() else digits.index(value)
    return max(1, min(365, count * {"天": 1, "日": 1, "周": 7, "星期": 7, "个月": 30, "月": 30}[match[2]]))


def meal_targets(message):
    slots = {"早": "breakfast", "午": "lunch", "中": "lunch", "晚": "dinner"}
    if re.search(r"早中晚|三餐|早午晚", message):
        return ["breakfast", "lunch", "dinner"]
    return list(dict.fromkeys(slots[m[0]] for m in re.findall(r"(?:早|午|晚)[餐饭]|(?:早上|中午|晚上)(?=吃)", message)))


def fallback_arguments(action, message, sport):
    if action == "trend":
        return {"days": requested_days(message),
                "exercise": next((topic for topic in TOPICS["fitness"] if topic in message), "") if sport == "fitness" else ""}
    if action == "video":
        return {"topic": next((topic for topic in TOPICS[sport] if topic in message), SPORTS[sport] + "基础")}
    if action == "meal":
        return {"meal": next(iter(meal_targets(message)), "dinner")}
    return {}


def diet_constraints(text, *, allow_food_list=False):
    exclusions = []
    vegetarian = False
    for part in re.split(r"[。！!？?；;，,\n]|但是|但|也(?=不吃|不能吃)", text):
        part = part.strip()
        if not part or re.match(r"(?:无|没有|没别的|不过敏)", part):
            continue
        vegetarian |= bool(re.search(r"素食|只吃素|全素|纯素", part) and not re.search(r"不吃素|不是素食|非素食", part))
        if match := re.search(r"([^也都]+?)(?:也|都)?(?:别放|不要|换掉|不吃|别用)(?:了|吧)?$", part):
            foods = match[1]
        elif match := re.search(r"(?:不吃|不能吃|避免吃|不想吃|别放|不要放|不放|去掉|换掉|不要|忌口|过敏原|过敏\s*[:：])\s*[:：]?\s*(.+)$", part):
            foods = re.split(r"换成|改成|换一个|就好|谢谢|可以吗|[了吧?？]$", match[1])[0].strip()
        elif match := re.search(r"(?:对\s*)?(.+?)\s*(?<!不)过敏", part):
            foods = re.sub(r"^(?:我(?:也|还)?(?:对)?|对)", "", match[1]).strip()
            foods = re.sub(r"(?:严重|轻度|轻微|有点|有|会|也|都)\s*$", "", foods)
        elif allow_food_list:
            foods = part
        else:
            continue
        foods = re.sub(r"^(?:我|今天|这次|这顿|午餐|中餐|晚餐|早餐|午饭|晚饭|早饭|里|的|也|请|把)+", "", foods)
        foods = re.split(r"顺便|帮我|给我|搭配|推荐|换个|安排", foods)[0]
        exclusions.extend(food for term in re.split(r"[、和或及与]", foods)
                          if (food := re.sub(r"^任何\s*|(?:有点|会|会引起)?过敏$", "", term.strip()).strip())
                          and food not in {"无", "没有"})
    return exclusions, vegetarian


async def search_videos(sport, topic, live):
    # Only public sports keywords are sent to the video service.
    safe_topic = next((item for item in TOPICS[sport] if item in topic), SPORTS[sport] + "基础")
    query = f"{SPORTS[sport]} {safe_topic} 教学" if not safe_topic.startswith(SPORTS[sport]) else f"{safe_topic} 教学"
    result = {"source": "哔哩哔哩", "query": query, "items": [],
              "search_url": "https://search.bilibili.com/all?" + urlencode({"keyword": query})}
    if not live:
        return {**result, "status": "preview"}
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as client:
            response = await client.get(
                "https://api.bilibili.com/x/web-interface/search/type",
                params={"search_type": "video", "keyword": query},
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
                         "Referer": "https://www.bilibili.com/"},
            )
            response.raise_for_status()
            payload = response.json()
        if payload.get("code") != 0:
            return {**result, "status": "unavailable", "external_code": str(payload.get("code"))[:30]}
        seen = set()
        ranked = []
        for item in payload["data"].get("result") or []:
            video_id = item.get("bvid", "")
            title = html.unescape(re.sub(r"<[^>]+>", "", item.get("title", ""))).strip()
            if not re.fullmatch(r"BV[0-9A-Za-z]{10}", video_id) or video_id in seen or not title:
                continue
            seen.add(video_id)
            if safe_topic not in title and not safe_topic.endswith("基础"):
                continue
            rank = int(bool(re.search(r"教学|入门|动作|技巧|教程|正确|怎么|要领|示范", title)))
            if rank:
                ranked.append({"title": title[:150], "author": str(item.get("author", ""))[:60],
                               "url": f"https://www.bilibili.com/video/{video_id}/"})
        result["items"] = ranked[:3]
        return {**result, "status": "ok" if result["items"] else "empty"}
    except httpx.HTTPStatusError as error:
        return {**result, "status": "unavailable", "http_status": error.response.status_code}
    except (httpx.RequestError, ValueError, TypeError, AttributeError, KeyError) as error:
        return {**result, "status": "unavailable", "error_type": type(error).__name__}


def meal_suggestions(args):
    if args.meal == "breakfast":
        groups = {"主食": ("燕麦", "全麦面包", "蒸红薯"), "蛋白质": ("水煮鸡蛋", "无糖豆浆", "清蒸豆腐"),
                  "蔬果": ("番茄", "苹果", "黄瓜")}
    else:
        groups = {"主食": ("糙米饭", "蒸红薯", "全麦面条"), "蛋白质": ("清蒸鱼", "鸡胸肉", "清蒸豆腐", "鹰嘴豆"),
                  "蔬果": ("清炒西兰花", "胡萝卜", "菠菜")}
    vegan = ("清蒸鱼", "鸡胸肉", "水煮鸡蛋")
    aliases = {"麸质": ("燕麦", "全麦"), "小麦": ("全麦",), "海鲜": ("鱼",), "鱼类": ("鱼",),
               "大豆": ("豆浆", "豆腐"), "黄豆": ("豆浆", "豆腐"), "豆制品": ("豆浆", "豆腐"), "豆类": ("豆",),
               "蛋类": ("蛋",), "禽肉": ("鸡胸肉",), "鸡肉": ("鸡胸肉",), "米饭": ("米",)}
    options, matched = [], []
    for group, foods in groups.items():
        allowed = [food for food in foods if not (args.vegetarian and food in vegan)
                   and not any(term and term in food for item in args.exclusions for term in aliases.get(item, (item,)))]
        for term in args.preferred:
            if choice := next((food for food in allowed if term in food), None):
                allowed.remove(choice)
                allowed.insert(0, choice)
                matched.append(term)
        if allowed:
            options.append({"label": group, "foods": allowed[:2]})
    if set(args.preferred) - set(matched):
        return {"status": "no_valid_options", "meal": args.meal, "missing_groups": [],
                "message": "要换的食材不在符合本餐和忌口的选项内，暂未替换。可以换一种食材。"}
    missing = [group for group in ("主食", "蛋白质") if not any(option["label"] == group for option in options)]
    if missing:
        return {"status": "no_valid_options", "meal": args.meal, "missing_groups": missing,
                "message": f"按你的过敏和忌口筛选后，缺少可用的{'、'.join(missing)}，暂时无法搭配一顿餐。"}
    return {"status": "ok", "meal": args.meal, "groups": options, "source": "国家卫生健康委员会",
            "source_url": MEAL_SOURCE}


async def _call_tool(action, name, arguments, *, sport, profile, store, live_external):
    if action == "trend":
        return await call_local_tool(str(store.path), store.user_id, sport, name, arguments.model_dump())
    if action == "video":
        return await search_videos(sport, arguments.topic, live_external)
    if action == "meal":
        return meal_suggestions(arguments)
    if action == "info":
        return {"status": "ok", "profile": profile, "source": "owner_profile_and_confirmed_intake"}
    if action == "constraints":
        return {"status": "ok", "available_minutes": profile["available_minutes"],
                "equipment": profile["equipment"], "injury_status": profile.get("injury_status", ""),
                "rules": ["不猜测负重或用户身体指标", "不提供医疗诊断或康复处方", "存在伤痛不加大强度", "计划保存后仍需本人确认"]}
    return {"status": "ok", "sport": sport, **{key: profile[key] for key in
            ("available_minutes", "has_partner", "has_court", "equipment")}}


def _amend_meal(arguments, message, previous):
    """Amend only the meal being discussed, keeping its restrictions."""
    prior = previous["arguments"]
    if not re.search(r"早餐|午餐|晚餐|早饭|午饭|晚饭|中午|晚上|早上", message):
        arguments.meal = prior["meal"]
    arguments.vegetarian |= prior.get("vegetarian", False)
    arguments.exclusions.extend(prior.get("exclusions", []))
    if re.search(r"换|去掉|别放|不吃|不要", message):
        for group in previous["result"].get("groups", []):
            labels = [group["label"]] + (["蔬菜", "配菜"] if group["label"] == "蔬果" else [])
            named = [item for item in group["foods"] if item in re.split("换成|改成|换为|改为", message)[0]]
            if named:
                arguments.exclusions.extend(named)
            elif any(label in message for label in labels) or re.fullmatch(r"(?:再|那)?换(?:一个|个|一下|别的)[吧呢。！! ]*", message):
                arguments.exclusions.extend(group["foods"][:1])


def _meal_choices(message):
    return re.findall(r"(?<![不别])(?:换成|改成|换为|改为|换个|想吃|要吃|改用|换用|加上)\s*(?:点|一些)?"
                      r"(红薯|糙米饭|米饭|面条|鱼|鸡胸肉|豆腐|鹰嘴豆|西兰花|胡萝卜|菠菜|燕麦|面包|鸡蛋|豆浆|番茄|苹果|黄瓜)", message)


def _usable_receipt(action, result):
    """Check the actual payload before it reaches a chart, a confirmation or a model."""
    status = result.get("status")
    if status != "ok":
        if status == "ambiguous":
            choices = result.get("choices")
            return isinstance(choices, list) and bool(choices) and all(isinstance(c, str) for c in choices)
        if status == "no_valid_options":
            return isinstance(result.get("message"), str) and bool(result["message"])
        return status in {"empty", "preview", "unavailable"}
    if action == "trend":
        points, metric = result.get("points"), result.get("metric")
        return (type(result.get("days")) is int and 1 <= result["days"] <= 365
                and metric in {"weight_kg", "score", "wins"} and isinstance(points, list) and bool(points)
                and all(isinstance(p, dict) and type(p.get(metric)) in (int, float)
                        and math.isfinite(p[metric]) for p in points))
    if action == "meal":
        groups = result.get("groups")
        return (isinstance(groups, list)
                and all(isinstance(g, dict) and isinstance(g.get("foods"), list) and g["foods"]
                        and all(isinstance(f, str) and f for f in g["foods"]) for g in groups)
                and {"主食", "蛋白质"} <= {g.get("label") for g in groups})
    if action == "video":
        items = result.get("items")
        return isinstance(items, list) and bool(items) and all(
            isinstance(i, dict) and i.get("title") and i.get("url") for i in items)
    return True


async def _execute_tool(action, raw, mode, deadline, *, message, sport, profile, workflow, store, live_external, trace_steps, parent, turn=None):
    name = ACTIONS[action]
    selection = trace("tool_select", None, "为当前请求选择业务工具", parent_span_id=parent,
                      status="warning" if mode == "fallback" else "ok",
                      input={"allowed": [name]}, output={"mode": mode, "selected": [name]})
    trace_steps.append(selection)

    started = time.perf_counter()
    transport = {"trend": "mcp/stdio", "video": "external/https" if live_external else "preview"}.get(action, "local")
    call_input = {"tool": name, "arguments": raw, "selected_by": mode, "transport": transport}
    status, output = "ok", {}
    try:
        try:
            arguments = TOOLS[name][0].model_validate(raw)
        except ValidationError:
            status, output = "error", {"status": "invalid_arguments"}
            return None, "invalid_arguments"

        if action == "trend" and turn and turn.get("trend"):
            previous = turn["trend"]["arguments"]
            if not arguments.exercise:
                arguments.exercise = previous.get("exercise", "")
            if not re.search(r"[一二三四五六七八九十两\d]+(?:天|周|个月|星期)", message):
                arguments.days = previous.get("days", arguments.days)
        if action == "trend" and turn:
            if re.search(r"[一二三四五六七八九十两\d]+\s*(?:天|周|个月|星期)", message):
                arguments.days = requested_days(message)
            explicit = fallback_arguments("trend", message, sport)["exercise"]
            if explicit:
                arguments.exercise = explicit
            if turn.get("trend_choice"):
                arguments.exercise = turn["trend_choice"]
                arguments.days = turn["trend"]["arguments"].get("days", arguments.days)
        if action == "meal":
            targets = [] if turn and turn.get("daily_menu") else meal_targets(message)
            if turn and len(targets) == 1:
                arguments.meal = targets[0]
            if turn and turn.get("previous_meal"):
                _amend_meal(arguments, message, turn["previous_meal"])
            excluded = list(arguments.exclusions)
            if turn:
                excluded.extend(turn.get("rules", {}).get("foods", []))
            collected = (turn or {}).get("diet") or (workflow or {}).get("collected", {})
            for value, is_saved in ((profile.get("restrictions"), True), (collected.get("restrictions"), True), (message, False)):
                terms, vegetarian = diet_constraints(value or "", allow_food_list=is_saved)
                excluded.extend(terms)
                arguments.vegetarian |= vegetarian
            arguments.exclusions = list(dict.fromkeys(excluded))
            if collected.get("taste") in ("素食", "纯素", "全素"):
                arguments.vegetarian = True
            if turn:
                arguments.preferred = _meal_choices(message)
                prior = turn.get("previous_meal") or {}
                if prior.get("result", {}).get("status") == "ok":
                    carried = [term for term in prior["arguments"].get("preferred", [])
                               if not any(term in exc or exc in term for exc in arguments.exclusions)]
                    arguments.preferred = list(dict.fromkeys(carried + arguments.preferred))
        call_input["arguments"] = arguments.model_dump()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError
        result = await asyncio.wait_for(
            _call_tool(action, name, arguments, sport=sport, profile=profile, store=store, live_external=live_external),
            timeout=remaining,
        )
        if time.monotonic() >= deadline:
            raise TimeoutError
        if not isinstance(result, dict) or (turn and not _usable_receipt(action, result)):
            status, result = "error", {"status": "unavailable", "error_type": "InvalidToolResult"}
        elif result.get("status") in {"unavailable", "no_valid_options"}:
            status = "warning"
        elif (turn and turn.get("daily_menu") and action == "meal" and arguments.meal == "dinner"
              and not arguments.preferred and result.get("status") == "ok"):
            # Prefer the second eligible option for dinner when a full day was requested.
            for group in result["groups"]:
                if len(group["foods"]) > 1:
                    group["foods"].reverse()
        output = {key: value for key, value in result.items() if key != "points"} if action == "trend" else result
    except (asyncio.TimeoutError, TimeoutError, asyncio.CancelledError) as error:
        status = "error"
        output = {"status": "unavailable", "error_type": "TimeoutError"}
        if isinstance(error, asyncio.CancelledError):
            raise
        return None, "tool_timeout"
    except Exception as error:
        # Exception also covers exception groups on runtimes that support them.
        status, result = "error", {"status": "unavailable", "error_type": type(error).__name__}
        output = result
    finally:
        trace_steps.append(trace("tool_call", started, name, status=status, parent_span_id=selection["span_id"],
                                 input=call_input, output=output))
    return {"name": name, "arguments": call_input["arguments"], "result": result}, None


async def execute_tools(actions, *, message, sport, profile, provider, store, live_external, trace_steps, parent, workflow=None, turn=None):
    """Observe tool results before choosing again; enforce a per-request budget."""
    from .providers import BailianError, select_bailian_tools

    limits = {"rounds": 3, "calls": 6, "seconds": 45, "failures": 2}
    deadline = time.monotonic() + limits["seconds"]
    results, seen = [], set()
    calls_used = failures = 0
    reason = "round_limit"
    allowed = {ACTIONS[action]: action for action in actions}
    slots = ["breakfast", "lunch", "dinner"] if turn and turn.get("daily_menu") else meal_targets(message)
    local_calls = []
    for name, action in allowed.items():
        if action == "meal" and turn and len(slots) > 1:
            local_calls.extend({"name": name, "arguments": {"meal": meal}} for meal in slots)
        else:
            local_calls.append({"name": name, "arguments": fallback_arguments(action, message, sport)})
    for round_number in range(1, limits["rounds"] + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reason = "deadline"
            break
        # The selection endpoint has already bound an exact set of read-only tools.
        mode = "model" if provider == "bailian" and not (turn or {}).get("fixed_selection") else "local"
        calls = local_calls
        if mode == "model":
            started = time.perf_counter()
            try:
                context = (message, sport, schemas(actions))
                decision = select_bailian_tools(*context, results) if results else select_bailian_tools(*context)
                calls, attempts = await asyncio.wait_for(decision, timeout=remaining)
            except (BailianError, asyncio.TimeoutError, TimeoutError) as error:
                trace_steps.append(trace("loop_decision", started, "工具决策暂时不可用", status="warning", parent_span_id=parent,
                    output={"round": round_number, "error_type": type(error).__name__}))
                reason = "decision_unavailable"
                if results:
                    break
                mode, calls = "fallback", local_calls
            else:
                trace_steps.extend(attempt_spans(attempts, parent, node="tool_model"))
                trace_steps.append(trace("loop_decision", started, "根据请求与工具结果选择下一步", parent_span_id=parent,
                    output={"round": round_number, "selected": [call.get("name") for call in calls], "observation_count": len(results)}))
                if time.monotonic() >= deadline:
                    reason = "deadline"
                    break
                if not calls:
                    # Complete omitted, explicitly requested reads in the existing budget.
                    # An actual failure is never treated as a missing tool selection.
                    def slot(item):
                        meals = item["name"] == ACTIONS["meal"] and len(slots) > 1
                        return item["name"], item["arguments"].get("meal") if meals else None

                    done = {slot(item) for item in results}
                    missing = [c for c in local_calls if slot(c) not in done]
                    if failures:
                        # A malformed selection may have skipped local prerequisites. Supply
                        # fixed empty arguments, but never retry an unavailable business tool.
                        missing = [c for c in missing if allowed[c["name"]] in {"info", "constraints"}]
                    if not turn or not missing:
                        reason = "model_finished"
                        break
                    mode, calls = "fallback", missing
                    reason = "local_completion"

        round_stop = None
        calls_before, results_before = calls_used, len(results)
        for call in calls:
            if time.monotonic() >= deadline:
                round_stop = "deadline"
                break
            name, raw = call.get("name"), call.get("arguments")
            fingerprint = json.dumps([name, raw], sort_keys=True, ensure_ascii=False)
            stop = None
            if name not in allowed or fingerprint in seen:
                failures += 1
                trace_steps.append(trace("loop_guard", None, "拦截重复或未授权工具", status="warning", parent_span_id=parent,
                    output={"tool": name, "reason": "duplicate_or_unauthorized"}))
            else:
                seen.add(fingerprint)
                calls_used += 1
                item, stop = await _execute_tool(allowed[name], raw, mode, deadline, message=message, sport=sport,
                    profile=profile, workflow=workflow, store=store, live_external=live_external, trace_steps=trace_steps, parent=parent,
                    turn=turn)
                if item is not None:
                    results.append(item)
                failures += int(item is None or item["result"].get("status") == "unavailable")
            if failures >= limits["failures"]:
                round_stop = "failure_limit"
                break
            # A local timeout can leave time for later independent actions in the batch.
            # Keep the original hard limit and never retry a call that timed out.
            deadline_hit = stop == "tool_timeout" and (not turn or time.monotonic() >= deadline)
            if deadline_hit or calls_used >= limits["calls"]:
                round_stop = "tool_timeout" if deadline_hit else "call_limit"
                break

        if round_stop:
            reason = round_stop
            break
        if mode != "model":
            if mode == "local":
                reason = "local_finished"
            break
        if len(results) == results_before:
            reason = "repeated_or_unauthorized" if calls_used == calls_before else "invalid_arguments"
            break

    trace_steps.append(trace("loop_stop", None, "工具循环已结束",
        status="ok" if reason in {"model_finished", "local_finished"} else "warning", parent_span_id=parent,
        output={"reason": reason, "calls": calls_used, "failures": failures, "limits": limits}))
    return results
