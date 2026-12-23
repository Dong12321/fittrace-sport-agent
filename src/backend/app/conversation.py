"""Resolve conversational references and present facts from the authenticated context."""
import re
from datetime import datetime, timedelta, timezone

from .function_tools import ACTIONS, TOPICS, SPORTS, meal_targets, requested_actions, requested_days
from .intent import reported_effort, requests_training_write
from .record_details import metric_summary
from .coaching_workflow import NUTRITION_PLAN, _normalize_time
from .models import Profile
from .understanding import asks_for_plan, asks_for_revision, declines_plan

PROFILE_FIELDS = {
    "name": ("称呼", r"姓名|名字|昵称|我叫|我是谁"),
    "goal": ("目标", r"目标|想练什么|练什么来着"),
    "equipment": ("器材", r"器材|器械|装备|有什么可用"),
    "available_minutes": ("单次时间", r"时长|多久|几分钟|多少分钟|时间"),
    "days_per_week": ("每周频率", r"每周|一周|频率"),
    "level": ("水平", r"水平|阶段"),
    "has_court": ("场地", r"场地|球场"),
    "has_partner": ("搭档", r"搭档|球友"),
    "restrictions": ("饮食限制", r"忌口|过敏|不吃什么|饮食限制"),
    "taste": ("口味", r"口味|喜欢吃"),
    "height_cm": ("身高", "身高"), "weight_kg": ("体重", "体重"),
    "age": ("年龄", r"年龄|几岁|多大"), "injury_status": ("伤病情况", r"伤病情况|伤痛记录"),
    "activity": ("日常活动", "活动量|日常活动"),
}
LEVELS = {"beginner": "入门", "intermediate": "进阶", "advanced": "熟练"}
UNITS = {"height_cm": " 厘米", "weight_kg": " 公斤", "age": " 岁",
         "available_minutes": " 分钟", "days_per_week": " 天"}
PROFILE_WORDS = "|".join(pattern for _, pattern in PROFILE_FIELDS.values())
QUERY = r"看看|再看|看下|看一眼|看一下|瞅瞅|瞧瞧|查|调出|告诉我|给我看|翻翻|列出|还有啥|哪些|哪几|啥|什么|几[个组次天分岁]|多少|多久|多重|多高|来着|有没有|是啥|吗|呢|[?？]"
PAST = r"上次|上回|上一回|上一次|上趟|最近一次|最后一次|上回那次|上个训练日"
REPEAT = re.compile(r"(?:照|按|跟|沿用|重复|照着|按照)(?:我)?(?:上次|上回|上一次|上一回)(?:的|那套|一样|来|练|做|安排)|还是上回那套|上(?:回|次).{0,6}再来一(?:次|套|遍)")
NO_PLAN = r"(?:不需要|不想|不要|不用|无需|别)(?:再|帮我|给我)?(?:安排|生成|制定|排)(?:任何|什么|新的?)?(?:训练|计划|课表)"
HISTORY_FOLLOW = r"(?:那|我|上次|上回|然后|大概|做了|练了|一共|每组|总共|的|呢|啊|了|有|是|几|多少|几组|几次|次数|组数|重量|难度|时长|多久|公斤|千克|分钟|负重|感觉|感受|备注|[，,?？。 ])+"
PERIOD = r"(?:近|最近|过去)?[一二三四五六七八九十两\d]+(?:天|周|个月|星期)"
TRAINING_REQUEST = r"拟.{0,5}(?:训练|计划)|(?:安排|制定|调整|来个|来一份|排个|设计|改).{0,10}(?:训练|计划|练习|分钟|一刻钟)|(?:今天|今晚|明天|这次|下次|下一次).{0,6}练(?:什么|点啥|啥|一会儿|多久好)|给我练"
MEAL_REQUEST = r"(?:吃|整|来)(?:点儿?|些|个)?(?:啥|什么|点什么)|早饭|午饭|晚饭|早上吃|晚上吃|中午吃|练完吃|(?:早餐|午餐|晚餐|训练餐).{0,8}(?:弄|配|换|吃|来|咋|怎么|整|建议|呢)|(?:来|配|弄|整|安排|给|和|加个).{0,8}(?:早餐|午餐|晚餐|训练餐)"
TREND_REQUEST = (r"走势|趋势|(?:最近|近|这周|上周|这段时间|过去).{0,14}(?:表现|有没有进步|怎么样了|进展|提升了|涨没涨|变化|有起色)"
                 r"|(?:最近|过去|近|这周|上周|这段时间).{0,12}(?:重量|成绩|负重|评分)(?:咋样|怎么样|如何|多少|是多少)")
MEAL_EDIT = r"别放|不放|去掉|换掉|换一个|换个|换成|不要|不吃|改成|再加|不想吃|别用|换一下|换别的|过敏|忌口|只吃素|吃素|素食"
MEAL_FOOD = r"米饭|糙米|鸡胸|鸡肉|豆腐|豆浆|鸡蛋|蛋白质|主食|蔬菜|蔬果|红薯|面条|鱼|菠菜|燕麦|吐司|花生|素食|晚餐|早餐|午餐|面包|西兰花|鹰嘴豆|食材|口味|配菜|全麦|胡萝卜|过敏|忌口"
MEAL_NEGATION = r"(?:不用|不要|不想|无需|别|不必)(?:再|给我|帮我|你)*\s*(?:安排|推荐|搭配|配|做|看|查|管|提)?(?:一顿)?(?:早餐|午餐|晚餐|饭|配餐|饮食|食谱|晚饭|训练餐)"
NON_PERSONAL = r"怎么(?:查|看|填|记录|设置|改)|如何(?:查|看|填|记录|设置|改)|什么是|有什么用|有什么好处|是什么意思|知识|原理"
ASK_OTHER = r"(?:查看|调出|查|看下|看看|给我|告诉我|读取|显示|列出).{0,12}(?:别人|其他人|别的用户|其他用户|他人|朋友|他的|她的|其他账号).{0,10}(?:档案|记录|体重|计划|成绩|数据|趋势|资料|信息)"
CLAUSES = re.compile(r"[，,。；;！!\n]|(?<=[？?])|顺(?:便|带)|然后|同时|再帮我|还有(?=(?:上|我|查|看|给))"
                     r"|(?:以及|和)(?=(?:上(?:次|回)(?!的?(?:一样|相同|照旧))|我(?:的|上次|最近)))")
SPOKEN_PLAN = re.compile(
    r"(?:今天|今晚|明天|这次|下次).{0,6}练(?:什么|点啥|啥)|(?:给我|帮我)排.{0,14}(?:训练|计划|课表)|"
    r"(?:徒手|在家|自己|一个人)练(?:训练|一下|一会儿|一会|一组)?$|"
    r"(?:训练|练习|练|时间)(?:只要|只有|就|改成|改为|剩下)?\s*[一二两三四五六七八九十半\d]+(?:分钟|个?小时|刻钟)|"
    r"(?:分钟|小时|刻钟|在家|一个人).{0,18}(?:帮我|给我)?(?:安排一下|安排下|排一下|排个练习)")
RELATIVE_TIME = re.compile(r"^(?:(?:把)?(?:训练|计划|总时长|时间|时长))?(?:再)?(减(?:少|掉)?|少(?:练)?|缩短|多(?:练)?|增加|加(?:上)?|延长)\s*(\d{1,3})\s*分钟(?:吧|就好)?$")


def _relative_minutes(part, draft):
    if draft and (match := RELATIVE_TIME.fullmatch(_normalize_time(part))):
        sign = -1 if match[1].startswith(("减", "少", "缩")) else 1
        return f"改成{draft['total_minutes'] + sign * int(match[2])}分钟"
    return part


def anchored(previous, key, history):
    """Follow a server-issued pointer only within the supplied owner/sport/mode history."""
    run_id = (previous or {}).get("links", {}).get(key)
    return next((run for run in history if run.get("run_id") == run_id), None) if run_id else None


def link_turn(run, previous, *, carry=False, clear=()):
    # A new task replaces its own reference. Questions unrelated to a live task end the context.
    links = dict((previous or {}).get("links", {})) if carry else {}
    if run.get("workflow") and run["workflow"].get("status") in {"ready", "waiting_information"}:
        if run["workflow"]["kind"] == "training":
            links["plan"] = run["run_id"]
        else:
            links["nutrition"] = run["run_id"]
    if run.get("nutrition_workflow"):
        links["nutrition"] = run["run_id"]
    if run.get("tool_action"):
        links["record"] = run["run_id"]
    if run.get("rule_proposal"):
        links["rule"] = run["run_id"]
    for item in run.get("tool_results", []):
        if item["name"] == "suggest_training_meal" and item["result"].get("status") in {"ok", "no_valid_options"}:
            links["meal"] = run["run_id"]
            if slot := item["arguments"].get("meal"):
                links["meal_" + slot] = run["run_id"]
        if item["name"] == "get_training_trend" and item["result"].get("status") in {"ok", "ambiguous", "empty"}:
            links["trend"] = run["run_id"]
    for key in clear:
        links.pop(key, None)
    return links


def _last_result(run, name):
    return next((item for item in reversed((run or {}).get("tool_results", [])) if item["name"] == name), None)


def analyze(message, history, sport, shortcut=None):
    """Discover independent user tasks. No permission to write is inferred here."""
    prev = history[0] if history else {}
    parts = [p.strip() for p in CLAUSES.split(message) if p.strip()]
    denied = bool(re.search(ASK_OTHER, message))
    if denied:
        # Retain only separate, explicitly first-person reads. Do not pass a rejected
        # clause to classification tools or let its exercise/date affect a real query.
        parts = [p for p in parts if not re.search(ASK_OTHER, p) and re.search(r"我(?:的|本人|近|上|这|过去|最近|平时)", p)]
        message = "，".join(parts)
    if len(parts) > 1 and re.fullmatch(r"(?:帮我|给我)?(?:查一下|看一下|看看|瞅瞅|列出来)", parts[-1]):
        parts[-2:] = [parts[-1] + parts[-2]]
    reads = []
    queries = {}
    for part in parts:
        if re.search(NON_PERSONAL, part) or re.search(r"(?:不用|不要|别|无需)(?:再|帮我)?(?:查|看|读|提|显示)", part):
            continue
        # In "我没什么目标", 什么 belongs to a negative statement. Keep actual
        # questions such as "有没有什么忌口" and other clauses in the same message.
        query_text = re.sub(r"(?<!有)没(?:有)?(?:啥|什么)", "", part)
        question = re.search(QUERY, query_text) or re.fullmatch(r"我的?(?:可用|训练|个人)?(?:" + PROFILE_WORDS + r")", part)
        before = len(reads)
        if re.search(r"胜率|胜负|命中率|投篮数据|投篮表现|赢了几|赢了多少|投中了几", part) and re.search(
                r"我|最近|上次|这几次|查|看|如何|改善|表现|多少|几成", part) and not re.search(r"如何提高|怎么提高|怎么计算|如何计算", part):
            reads.append("history")
        if re.search(r"(?:查|看|调出|列出).{0,18}(?:档案|计划|个人资料)[、和以及 ]+(?:训练)?记录", part):
            reads.append("history")
        if (re.search(r"装备库|我的装备|我的球拍|我的球鞋|我存的器械|我的球线|登记的器材|器材库", part)
                and (question or re.fullmatch(r"我的装备|装备库|器材库", part))):
            reads.append("equipment")
        elif ((re.search(r"档案|个人资料|我的资料|个人信息|我的训练条件", part)
             and (question or re.fullmatch(r"(?:我的?)?(?:训练档案|档案|个人资料|训练条件|个人信息)", part)))
            or (question and re.search(PROFILE_WORDS, part)
                and (re.search(r"我|平时|来着|之前填|档案|目前的", part)
                     or (not re.search(PERIOD, part) and any(t["kind"] == "profile" for t in prev.get("tasks", []))))
                and not re.search(PAST + r"|这次|今天|练了|练完|能练|运动了|训练了|怎么|如何|适合|应该|减脂要", part))):
            reads.append("profile")
        if (re.search(PAST, part) and not REPEAT.search(part) and
                (question or re.search(r"记录|成绩|训练情况|练了|重量|组数|怎么样|回顾|练的|最近一次训练$", part))
                and not re.search(r"计划|草稿|安排|吃|晚餐|视频|怎么做", part)):
            reads.append("history")
        elif re.search(r"(?:我|这周|本周|上周|最近|近|过去|查|看|今天|昨天).{0,14}(?:训练记录|训练情况|训练次数|打了几|练得咋样|练得怎么样|练得如何|训练得怎么样|都干了些啥|(?:运动|训练|练)(?:了|过)(?:几|多少|什么|啥|多久|多长时间))", part):
            if not re.search(r"记录一下|帮我记录|制定|调整|安排|复盘|总结", part):
                reads.append("history")
        if (re.search(r"计划|课表|草稿|安排", part) and
                re.search(r"当前|现在|正在|已经|生效|采用的|我的|查|看看|看一下|看下|调出|刚才的|这份|今天的", part)
                and not re.search(r"怎么|如何|制定|解释|改|调整|换|取消|不要|确认|生成|创建|为什么|有什么用", part)
                and (question or re.search(r"当前计划|我的计划|我的训练计划|生效的计划", part))):
            reads.append("current_plan")
        for item in reads[before:]:
            queries[item] = queries.get(item, "") + part
    if not reads and any(t["kind"] == "history" for t in prev.get("tasks", [])):
        rest = re.sub("|".join(TOPICS[sport]), "", message)
        if re.fullmatch(HISTORY_FOLLOW, rest) and re.search(r"几|多少|多久|组数|重量|难度|时长|负重|感觉|备注|感受", rest):
            reads.append("history")
            queries["history"] = "上次" + message
    meal_run = anchored(prev, "meal", history)
    last = _last_result(meal_run, ACTIONS["meal"])
    targets = meal_targets(message)
    if last and len(targets) == 1:
        name = targets[0]
        meal_run = anchored(prev, "meal_" + name, history) or meal_run
        last = next((item for item in meal_run["tool_results"] if item["name"] == ACTIONS["meal"]
                     and item["arguments"].get("meal") == name), None)
    edit = bool(last and re.search(MEAL_EDIT, message) and
                (re.search(MEAL_FOOD, message) or
                 (not prev.get("draft_plan") and re.fullmatch(r"(?:那|再)?换(?:一个|个|一下|别的)(?:吧|呢)?[。！! ]*", message))))
    edit = edit and len(targets) <= 1 and not re.search("重新搭配|重新配|重新安排|另做一顿|明天的?[早午晚]", message)
    edit |= bool(last and re.fullmatch(r"(?:我想吃|想吃|要|来|换|改成)?(?:点|些|个)?(?:清淡|素食|全素|纯素|清爽)(?:的|些|一点)?[。！]*", message))
    negative = bool(re.search(MEAL_NEGATION, message))
    meal = not negative and (edit or bool(re.search(MEAL_REQUEST, message)) or shortcut == "meal" or len(targets) > 1
                             or any(re.fullmatch(r"(?:早餐|午餐|晚餐|配餐)[呢吧？?]*", p) for p in parts))
    repeat = any(REPEAT.search(p) and not re.search(r"不要照|不按|别按|不照|不想|如何|怎么|吃|餐", p) for p in parts)
    repeat |= bool(re.search(PAST, message) and re.search(r"照着来|再来一(?:套|遍|次)|再给我来一遍", message)
                   and not re.search("不要|别照|不想|上次吃", message))
    repeat |= bool(re.search(r"结合上次.{0,5}训练.{0,8}(?:给个建议|再来|安排)", message))
    # Negation and past tense in a history question should not suppress a separate plan.
    # In a record, the stated duration belongs to the completed session. Preserve
    # independent requests about the next session, even when both use minutes.
    logging = requests_training_write(message) or reported_effort(message)
    informal = any(SPOKEN_PLAN.search(p)
        and (not logging or re.search(r"下次|下一次|明天|后天|安排|改成|改为|计划|想练", p))
        and not re.search(
        r"练了|练过|(?:训练|练习).{0,5}(?:可以吗|好吗|有什么用|够吗)|怎么|如何|应该|曾经|上次|上回|昨天|别练|不练|不想练", p)
        for p in parts)
    if any(re.fullmatch(r"(?:请|给我|帮我)*(?:安排|排)(?:一下|下|个练习)[吧呢]?", p) for p in parts):
        informal |= any(re.search(r"分钟|小时|刻钟|在家|一个人|徒手", p) and not re.search(
            r"练了|练过|昨天|上次|上回|吃饭|做饭", p) for p in parts)
    no_plan = declines_plan(message) or bool(re.search(NO_PLAN + r"|(?:不用|不要|无需|别)再?(?:改|调整)(?:了|动)?(?:[，,。；;！! ]|$)", message))
    informal |= bool(re.search(r"(?:在家|现在|今天|下次|明天|半小时|分钟|刻钟).{0,18}(?:能练什么|怎么练|练点什么|练点啥)", message)
                     and not re.search(r"上次|练了|动作|技巧|要领|学", message))
    prior_plan = anchored(prev, "plan", history)
    if prior_plan:
        parts = [_relative_minutes(p, prior_plan.get("draft_plan")) for p in parts]
        informal |= any(re.search(r"(?:缩到|压到|缩短到|改到|改成|换成|延长到|只剩|只有|就剩).{0,8}(?:分钟|小时|刻钟)", p) for p in parts)
    explicit_plan = bool(re.search(r"(?:给个|给我|给一份|排个|做个|做一份|来份|定个).{0,16}(?:训练计划|训练安排|练习计划)", message))
    training = bool((repeat or informal or explicit_plan or asks_for_plan(message) or re.search(TRAINING_REQUEST, message)
                     or shortcut == "plan" or (asks_for_revision(message) and not edit))
                    and not no_plan)
    trend = _last_result(anchored(prev, "trend", history), "get_training_trend")
    follow_trend = bool(trend and not reads and (
        re.search(r"(?:换|改|看|那|只要).{0,6}" + PERIOD, message)
        or re.fullmatch(r"(?:那|再看|换成|看看)?(?:" + "|".join(TOPICS[sport]) + r")(?:呢|的呢|吧|如何)[?？。]*", message)))
    if trend and trend["result"].get("status") == "ambiguous":
        follow_trend |= any(choice in message for choice in trend["result"].get("choices", []))
    trend_query = any(re.search(TREND_REQUEST, p) and not re.search(NON_PERSONAL, p) for p in parts)
    trend_help = any(re.search(r"趋势|走势|复盘|进展", p) and re.search(NON_PERSONAL, p) for p in parts)
    review = shortcut != "trend" and any(re.search(r"复盘|总结|回顾|分析", p) and not re.search(NON_PERSONAL, p) for p in parts)
    teaching = trend_help or any(re.search(r"怎么做|怎么学|要领|动作讲解|发力技巧|教我|讲解|如何做", p)
                   and not re.search("视频|教学片|链接|晚餐|饮食", p) for p in parts)
    plan_clauses = [p for p in parts if p not in queries.values() and not re.search(
        r"器[械材](?:还)?(?:和|跟)?(?:上次|上回|原来|之前|刚才)?(?:一样|相同|不变|照旧)|其[余他]条件不变", p)]
    full_diet = bool(re.search(NUTRITION_PLAN, message))
    both = full_diet and training and bool(re.search(r"训练|健身计划|练习计划|练啥|练什么|徒手练", re.sub(NUTRITION_PLAN, "", message)))
    return dict(reads=list(dict.fromkeys(reads)), queries=queries, no_plan=no_plan, meal=meal, teaching=teaching,
                parallel_nutrition=both, full_diet=full_diet,
                plan_message="，".join(plan_clauses) if plan_clauses and (
                    len(plan_clauses) < len(parts) or any(p not in message for p in plan_clauses)) else message,
                previous_meal=last if edit and not negative else None,
                no_meal=negative, repeat=repeat, training=training, trend=trend if follow_trend else None,
                trend_query=trend_query, trend_help=trend_help, review=review,
                implicit_plan=(repeat or informal or explicit_plan or both) and training, denied=denied,
                owner_query=message if denied else None)


def route(turn, message, intent, decision, shortcut, draft_help):
    """Combine the classifier with explicit references. Writes always need a verb and a later confirmation."""
    if turn["denied"]:
        turn.update(record=False, meal=False, implicit_plan=False, teaching=False, direct=True,
                    requested=["trend"] if turn["trend_query"] else [], parallel_nutrition=False, full_diet=False)
        return intent
    if draft_help or intent in {"safety", "cancel_draft"}:
        turn.update(reads=[], record=False, meal=False, implicit_plan=False, teaching=False, requested=[], direct=False,
                    parallel_nutrition=False, full_diet=False)
        return intent
    turn["record"] = requests_training_write(message) and not re.search(
        r"怎么记录|如何记录|记录(?:里|中|的字段|需要|应该|有哪些)|记录.*(?:方法|有什么用)", message)
    # A report such as “刚练完” is a fact. It must not prevent answering a second request.
    requested = requested_actions(message, shortcut, "sport_qa" if intent == "training_record" else intent)
    for kind in decision.capabilities:
        if kind in {"meal", "trend"}:
            requested.append(kind)
        elif kind not in turn["reads"]:
            turn["reads"].append(kind)
    if decision.capabilities and intent in {"plan_adjust", "plan_create"}:
        turn["training"] = True
    if turn["meal"]:
        requested.append("meal")
    if turn["no_meal"] or ("profile" in turn["reads"] and re.search(r"不吃什么|不吃啥", message)):
        requested = [a for a in requested if a != "meal"]
    if turn["trend"] or turn["trend_query"] or "progress_review" in decision.secondary_intents:
        requested.append("trend")
    if turn["review"] and "trend" in requested and intent == "sport_qa" and not turn["teaching"]:
        intent = "progress_review"
    # A request for the last session or an explanation does not imply a trend calculation.
    if ("history" in turn["reads"] or turn["trend_help"]) and not (
            turn["trend_query"] or turn["review"] or shortcut == "trend"):
        requested = [a for a in requested if a != "trend"]
        if turn["trend_help"] and intent in {"progress_review", "clarify"}:
            intent = "sport_qa"
    if re.search(r"(?:别|不要|不用|不需要|无需).{0,6}(?:趋势|进展|复盘)", message):
        requested = [a for a in requested if a != "trend"]
    if turn["implicit_plan"] or (turn["training"] and (turn["meal"] or turn["reads"])):
        intent = "plan_adjust" if intent == "plan_adjust" else "plan_create"
        requested.append("plan")
    only_query = (turn["reads"] or turn["meal"] or turn["trend"]) and not turn["training"]
    if turn["no_plan"] or only_query:
        requested = [a for a in requested if a != "plan"]
        if intent != "training_record" and not (turn["review"] and intent == "progress_review"):
            intent = "sport_qa"
    requested = list(dict.fromkeys(requested))
    if intent == "training_record" and (requested or turn["reads"]):
        intent = "sport_qa"
    if intent == "clarify" and requested:
        intent = "progress_review" if requested == ["trend"] else "sport_qa"
    turn["requested"] = requested
    turn["direct"] = bool(turn["reads"] or requested) and "plan" not in requested and not turn["teaching"] and not turn["full_diet"] and not turn["review"] and (
        bool(turn["reads"] or shortcut or turn["trend"] or turn["trend_query"])
        or any(k in requested for k in ("meal", "video")))
    return intent


def profile_answer(message, profile):
    requested = [key for key, (_, pattern) in PROFILE_FIELDS.items() if re.search(pattern, message)]
    if not requested:
        requested = ["goal", "level", "available_minutes", "days_per_week", "equipment",
                     "has_court", "has_partner", "restrictions", "taste", "height_cm", "weight_kg", "age"]
    items = []
    for key in requested:
        value = profile.get(key)
        if value in (None, ""):
            value = "未填写"
        elif key == "level":
            value = LEVELS.get(value, value)
        elif isinstance(value, bool):
            value = "有" if value else "无"
        else:
            value = (f"{value:g}" if isinstance(value, float) else str(value)) + UNITS.get(key, "")
        items.append(PROFILE_FIELDS[key][0] + " " + value)
    return SPORTS[profile["sport"]] + "档案里，" + "，".join(items) + "。"


def _history_window(message, now):
    today = now.replace(hour=0, minute=0, second=0, microsecond=0)
    if "昨天" in message:
        return today - timedelta(days=1), today
    if "今天" in message:
        return today, now
    if re.search(r"这周|本周|上周|上个?星期|这星期|本星期", message):
        monday = today - timedelta(days=today.weekday())
        if re.search(r"上周|上个?星期", message):
            return monday - timedelta(days=7), monday
        return monday, now
    if re.search(r"上个?月|本月|这个月", message):
        first = today.replace(day=1)
        if re.search("上个?月", message):
            return (first - timedelta(days=1)).replace(day=1), first
        return first, now
    if re.search(r"最近|过去|近.{0,5}(?:周|天|个月|星期)", message):
        return now - timedelta(days=requested_days(message)), now
    return None


def history_answer(message, sessions, sport):
    term = next((t for t in TOPICS[sport] if t in message), None) if sport == "fitness" else None
    if term:
        sessions = [s for s in sessions if any(term in e["name"] for e in s.get("exercises", []))]
    window = _history_window(message, datetime.now(timezone.utc).astimezone())
    if window and not re.search(PAST, message):
        start, end = window
        sessions = [s for s in sessions if start <= datetime.fromisoformat(s["created_at"]).astimezone() < end]
    metric = metric_summary(message, sessions[:1] if re.search(PAST, message) else sessions)
    if metric:
        return metric
    if not sessions:
        return "empty", "没有找到符合条件的" + (term or SPORTS[sport]) + "训练记录。"
    row = sessions[0]
    summary = f"最近一次{term or SPORTS[sport]}记录，{row['minutes']} 分钟，主观难度 {row['difficulty']}/10。"
    if not re.search(PAST, message) and not term:
        summary = f"查到 {len(sessions)} 次训练，共 {sum(r['minutes'] for r in sessions)} 分钟。" + summary
    lines = [summary]
    for exercise in row.get("exercises", []):
        if term and term not in exercise["name"]:
            continue
        sets = exercise["sets"]
        counts = [f"{s['weight_kg']:g} 公斤 × {s['reps']} 次" if s['weight_kg'] else f"{s['reps']} 次" for s in sets]
        detail = "每组 " + counts[0] if len(set(counts)) == 1 else "、".join(counts)
        lines.append(f"{exercise['name']} {len(sets)} 组，{detail}。")
    if row.get("shots_attempted") is not None:
        lines.append(f"投篮 {row['shots_attempted']} 次，命中 {row['shots_made']} 次。")
    if row.get("wins") is not None:
        lines.append(f"比赛 {row['wins']} 胜 {row['losses']} 负。")
    if row.get("notes"):
        lines.append("训练备注　" + row["notes"])
    if not row.get("exercises") and sport == "fitness":
        lines.append("这次没有填写具体动作。")
    return "ok", "\n".join(lines)


def plan_answer(message, active, prior, store, sport):
    plan = active
    if re.search(r"草稿|刚才的|还没确认", message):
        plan = (prior or {}).get("draft_plan")
        if not plan or not store.is_pending_draft(plan["id"], sport):
            return "empty", "现在没有待确认的训练草稿。"
    if not plan and prior and prior.get("draft_plan") and not re.search("生效|采用", message):
        if store.is_pending_draft(prior["draft_plan"]["id"], sport):
            plan = prior["draft_plan"]
    if not plan:
        return "empty", "当前专项没有已采用的训练计划。"
    label = "待确认草稿" if plan["status"] == "draft" else "已采用计划"
    lines = [f"{label}　{plan['title']}，共 {plan['total_minutes']} 分钟。"]
    lines.extend(f"• {block['name']} {block['minutes']} 分钟" for block in plan["blocks"])
    return "ok", "\n".join(lines)


def read_answers(s, store, history):
    """Render read results without asking a language model to reconstruct private facts."""
    snapshot = s["context_snapshot"]
    previous = history[0] if history else {}
    rows = []
    for kind in s["turn"]["reads"]:
        query = s["turn"]["queries"].get(kind, s["message"])
        if kind == "profile":
            if snapshot["profile"] == Profile(sport=s["sport"]).model_dump():
                status, text = "empty", "这个专项的档案还没有个人信息，目前使用系统默认值。"
            else:
                status, text = "ok", profile_answer(query, snapshot["profile"])
        elif kind == "equipment":
            items = [item for item in store.equipment() if item["sport"] == s["sport"]]
            status = "ok" if items else "empty"
            text = "当前专项的装备库" + ("有" + "、".join(
                " ".join(filter(None, (item.get("brand"), item["name"], item.get("string_model"))))
                + (f" {item['tension_lbs']:g} 磅" if item.get("tension_lbs") else "") for item in items[:20])
                if items else "没有记录") + "。"
        elif kind == "history":
            # The model context is capped. Never present a truncated count as an all-time total.
            sessions = snapshot["sessions"]
            if len(sessions) >= 20:
                sessions = store.sessions(-1, sport=s["sport"])
            status, text = history_answer(query, sessions, s["sport"])
        else:
            prior = anchored(previous, "plan", history)
            status, text = plan_answer(query, snapshot["active_plan"], prior, store, s["sport"])
        rows.append({"kind": kind, "status": status, "text": text})
    return rows


def tool_reply(kind, item):
    result = item.get("result") or {}
    status = result.get("status")
    meal_name = {"breakfast": "早餐", "lunch": "午餐", "dinner": "晚餐"}.get(
        result.get("meal") or (item.get("arguments") or {}).get("meal"), "配餐")
    if kind == "meal":
        if status == "no_valid_options":
            return "blocked", result["message"]
        groups = result.get("groups") or []
        if status == "ok" and all(any(g.get("label") == label and g.get("foods") for g in groups)
                                  for label in ("主食", "蛋白质")):
            return "ok", meal_name + "可以搭配" + "、".join(g["foods"][0] for g in groups if g.get("foods")) + "。"
    if kind == "trend":
        if status == "empty":
            if result.get("metric") == "score":
                return "empty", "这段时间没有填写完成度的记录，暂时无法比较训练执行评分。"
            return "empty", "这段时间没有符合条件的训练记录。"
        if status == "ambiguous":
            return "waiting_information", "你要看哪个动作？" + "、".join(result.get("choices", []))
        if status == "ok" and result.get("points"):
            points, key = result["points"], result.get("metric")
            if key and key in points[-1] and key in points[0]:
                unit = {"weight_kg": " 公斤", "score": " 分", "wins": " 胜"}.get(key, "")
                values = f"最近一次 {points[-1][key]:g}{unit}"
                if len(points) > 1:
                    values = f"从 {points[0][key]:g}{unit} 到 {points[-1][key]:g}{unit}"
                return "ok", f"近 {result['days']} 天的{result.get('label','训练')}趋势，{values}。"
    if kind == "video":
        if status == "ok" and result.get("items"):
            return "ok", "已找到教学视频，见下方结果。"
        if status == "preview":
            return "preview", "离线演示提供视频搜索入口，没有联网检索。"
        if status == "empty":
            return "empty", "没有找到匹配的教学视频。"
    label = {"meal": meal_name, "trend": "训练趋势", "video": "教学视频"}[kind]
    return "failed", label + "查询失败，暂时没有可靠结果。可以稍后重试。"


def tool_outcomes(s):
    """An absent tool receipt cannot be counted as success, even for one of several meals."""
    rows = []
    workflow = s.get("workflow") or {}
    diet = s.get("nutrition_workflow") or (workflow if workflow.get("kind") == "nutrition" else {})
    daily = diet.get("status") == "ready"
    for action in s.get("actions", []):
        if action not in {"meal", "trend", "video"}:
            continue
        items = [r for r in s.get("tool_results", []) if r["name"] == ACTIONS[action]]
        if action == "meal":
            returned = {r["arguments"].get("meal") for r in items}
            slots = ["breakfast", "lunch", "dinner"] if daily else meal_targets(s["message"])
            items.extend({"arguments": {"meal": slot}} for slot in slots if slot not in returned)
            order = {slot: index for index, slot in enumerate(slots)}
            items.sort(key=lambda r: order.get(r["arguments"].get("meal"), len(slots)))
        if not items:
            items = [{}]
        for item in items:
            status, reply = tool_reply(action, item)
            row = {"kind": action, "status": status, "text": reply}
            if action == "meal" and len(items) > 1:
                row["meal"] = item["arguments"].get("meal")
            rows.append(row)
    return rows


def compose(s):
    """Account for every task separately, including failures and incomplete intakes."""
    rows = list(s.get("reads") or [])
    primary = s["generated"]["answer"]
    workflow = s.get("workflow") or {}
    outcomes = tool_outcomes(s)
    if s.get("turn", {}).get("denied"):
        rows.insert(0, {"kind": "scope", "status": "blocked", "text": primary})
    elif workflow.get("kind") and workflow.get("status") != "cancelled":
        kind = "plan" if workflow["kind"] == "training" else "nutrition"
        status = workflow["status"]
        if s.get("model") in {"tool_failure", "generation_failure"}:
            status = "failed"
        elif status == "ready":
            status = "draft" if s.get("draft_plan") else "blocked" if kind == "plan" else "ok"
            if kind == "nutrition" and any(t["kind"] == "meal" and t["status"] != "ok" for t in outcomes):
                # Report only the individual receipts. An overall "done" would be misleading.
                some_meals = any(t["kind"] == "meal" and t["status"] == "ok" for t in outcomes)
                status, primary = ("partial" if some_meals else "blocked"), "未能配齐三餐，下面是每一餐的结果。"
        rows.append({"kind": kind, "status": status, "text": primary})
    elif not s.get("turn", {}).get("direct"):
        status = {"clarify": "waiting_information", "cancel_draft": "cancelled"}.get(s["intent"], "ok")
        rows.append({"kind": s["intent"], "status": status, "text": primary})
    diet = s.get("nutrition_workflow")
    if diet and diet["status"] == "waiting_information":
        rows.append({"kind": "nutrition", "status": "waiting_information", "text": diet["answer"]})
    rows.extend(outcomes)
    return "\n\n".join(row["text"] for row in rows) or primary, [
        {k: v for k, v in row.items() if k != "text"} for row in rows]
