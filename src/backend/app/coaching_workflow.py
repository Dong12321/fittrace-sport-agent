"""Owner-scoped coaching intake. Collected facts are proposals, never profile writes."""
import re
from .plan_limits import equipment_set, update_equipment
from .understanding import asks_for_plan, asks_for_revision, returning_to_training, training_focus, understand_request

NUTRITION_PLAN = r"饮食计划|饮食方案|一日三餐|(?:一周|七天|7天|每日|每天|全天).{0,8}(?:食谱|配餐|饮食|三餐)|(?:减脂|增肌).{0,6}食谱"


QUESTIONS = {
    "equipment": "这次在哪里练、有哪些可用器材？例如家里徒手、哑铃或健身房。",
    "injury_status": "目前有伤病、疼痛或医生要求避免的动作吗？没有也请明确说“无伤痛”。",
    "weight_kg": "目前体重多少公斤？请写“体重 70kg”这样的格式。",
    "height_cm": "身高多少厘米？例如“身高 175cm”。",
    "age": "年龄多少岁？这版先为成年用户提供普通运动饮食建议。",
    "activity": "日常活动量怎样？例如久坐办公、经常走动或体力工作。",
    "restrictions": "有哪些过敏、忌口或特殊饮食限制？没有请明确说“无过敏、无忌口”。",
    "taste": "喜欢什么口味和常用食材？例如清淡、家常中餐或素食。",
    "goal": "这份计划主要想达到什么目标？例如减脂、增肌或保持体能。",
    "available_minutes": "单次可用多久？请填写 5–180 分钟。",
    "has_partner": "这次有搭档一起练习吗？请确认有搭档或自己练。",
    "has_court": "这次有可用场地吗？请确认有场地或没有场地。",
    "days_per_week": "每周计划练几天？请填写 1–7 天。",
}


def pending_workflow(store, sport, knowledge_mode=None, *, revise=False, prefer=None):
    # Follow only an explicit reference through an intervening read or meal edit.
    if knowledge_mode and hasattr(store, "chat_history"):
        runs = store.chat_history(sport, knowledge_mode)
    else:
        # Stateless intake and offline replay also accept a read-only runs() source.
        thread = getattr(store, "thread_id", None) or "legacy"
        runs = [r for r in store.runs() if r.get("thread_id", "legacy") == thread]
    turns = [r for r in runs if r.get("sport") == sport
             and (knowledge_mode is None or r.get('knowledge_mode', 'rag') == knowledge_mode)]
    previous = next(iter(turns), None)
    if previous:
        refs = previous.get("links", {})
        key = "nutrition" if prefer == "nutrition" else "plan"
        if prefer is None:
            key = "nutrition" if "nutrition" in refs else "plan"
        target = refs.get(key)
        if target and (prefer or not previous.get("workflow") or key == "nutrition"):
            previous = next((r for r in turns if r["run_id"] == target), None)
            if previous and key == "nutrition" and previous.get("nutrition_workflow"):
                previous = {"workflow": previous["nutrition_workflow"]}
    if (previous and (previous.get("workflow") or {}).get("status") == "blocked"
            and previous["workflow"].get("retry_field") == "equipment"):
        return {**previous["workflow"], "status": "waiting_information", "missing": ["equipment"],
                "invalid_fields": ["equipment"]}
    if previous and (previous.get("workflow") or {}).get("status") == "waiting_information":
        return previous["workflow"]
    if previous and revise:
        workflow = previous.get("workflow") or {}
        draft = previous.get("draft_plan")
        if (draft and workflow.get("kind") == "training" and workflow.get("status") == "ready"
                and store.is_pending_draft(draft["id"], sport)):
            return {**workflow, "revision_of": draft["id"], "plan_intent": "plan_adjust"}
    return None


# Store only explicit statements. Absence is different from a negative answer.
_AVAILABILITY = {
    "has_court": re.compile(
        r"(?P<no>没(?:有)?(?:搭档[和、也])?(?:场地|球场)|无(?:场地|球场)|在家|家里|"
        r"不(?:需要|依赖|用)场地|(?:没[有能]?|未)订[到上](?:球场|场地|球馆)|"
        r"(?:场地|球场|球馆)(?:被|还|临时)?(?:取消|没订[到上]|订不[到上]|不可用|用不了|没有|没了|不行))"
        r"|(?P<yes>有(?:场地|球场)|订[到上](?:了)?(?:球场|场地|球馆)|(?:球场|场地|球馆)(?:已|又|刚|刚刚)?(?:订好|可用|有$))"
    ),
    "has_partner": re.compile(
        r"(?P<no>没(?:有)?(?:(?:场地|球场)[和、也])?(?:搭档|球友|同伴)|无搭档|一个人|独自|单人练习|"
        r"不(?:用|要|需要|依赖)(?:搭档|球友)|没人陪|(?:搭档|球友|同伴)(?:临时|今天|又|刚说|说)?(?:不来|不能来|来不了|没空|有事|没有|没了))"
        r"|(?P<yes>有(?:搭档|球友|同伴|朋友陪练)|(?:搭档|球友|同伴)(?:刚说|今天|又)?(?:能来|可以来|来了|有空|有$))"
    ),
}


def _availability(message):
    changes, conflicts = {}, set()
    for clause in re.split(r"[，,。；;！!\n]|但是|不过", message):
        if re.search(r"如果|假如|假设|要是|可能|也许|不确定|不知道|未必|不一定|有没有|是否|吗|[?？]", clause):
            continue
        if re.search(r"(?:(?:球场|场地|球馆)[和、与](?:搭档|球友)|(?:搭档|球友)[和、与](?:球场|场地|球馆))都没", clause):
            changes.update(has_partner=False, has_court=False)
            conflicts.clear()
            continue
        for key, pattern in _AVAILABILITY.items():
            for match in pattern.finditer(clause):
                if match.lastgroup == "yes" and re.search(
                    r"(?:希望|想|准备|打算|争取|等|假定)(?:能|可以)?$|(?:还没|没|未|不)$", clause[:match.start()]
                ):
                    continue
                value = match.lastgroup == "yes"
                if re.search(r"但|刚|现在|临时|还是|其实|改成|改为|说错|取消|重新|后来|最终|今天|确认", clause):
                    conflicts.discard(key)
                elif key in changes and changes[key] != value:
                    conflicts.add(key)
                changes[key] = value
    return changes, conflicts


def availability_changes(message):
    changes, conflicts = _availability(message)
    return {key: value for key, value in changes.items() if key not in conflicts}


_CN_DIGITS = dict(zip("零一二三四五六七八九两", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 2)))
_CN_TENS = r"[一二三四五六七八九两]?十[一二三四五六七八九]?"
_CN_MINUTES = rf"[一二三四五六七八九两]百(?:{_CN_TENS}|零[一二三四五六七八九])?|{_CN_TENS}|[一二三四五六七八九两]"


def _normalize_time(text):
    """Normalise complete duration phrases only, leaving weights and repetitions alone."""
    def chinese_number(match):
        before, _, value = match[0].rpartition("百")
        amount = _CN_DIGITS.get(before, 0) * 100
        value = value.lstrip("零")
        if "十" in value:
            left, right = value.split("十")
            amount += _CN_DIGITS.get(left, 1) * 10 + _CN_DIGITS.get(right, 0)
        elif value:
            amount += _CN_DIGITS[value]
        return str(amount)

    def hours(match):
        whole, decimal, half, extra = match.groups()
        numerator = (int(whole) * 60 + (30 if half else 0) + int(extra or 0))
        if decimal:
            fraction, remainder = divmod(int(decimal) * 60, 10 ** len(decimal))
            if remainder or half or extra:
                return "0分钟"  # Unsupported precision must trigger clarification.
            numerator += fraction
        return f"{numerator}分钟"

    text = re.sub(r"一刻钟", "15分钟", text)
    text = re.sub(rf"(?:{_CN_MINUTES})(?=\s*(?:个?半?小时|分(?:钟)?|到|至|或))", chinese_number, text)
    text = re.sub(r"((?:只有|只剩|可用|练|改成|改为|安排)\s*\d+)\s*分(?=$|[，。？！,.!\s])", r"\1分钟", text)
    text = re.sub(r"(\d+)\s*个?小时半", r"\1个半小时", text)
    text = re.sub(r"(?<![\d.])(\d{1,4})(?:\.(\d{1,4}))?\s*个?(半)?小时(?:\s*(\d{1,2})\s*分(?:钟)?)?", hours, text)
    return re.sub(r"半个?小时", "30分钟", text)


def _uncertain_fields(message):
    fields = set()
    timed = _normalize_time(message)
    if not re.search(r"说错|改成|改为|缩短|延长|其实|最后|最终", timed):
        limit = re.search(r"(?:只有|只剩|最多|不超过)\s*(\d{1,4})\s*分钟", timed)
        request = re.search(r"(?:安排|制定|设计)\s*(\d{1,4})\s*分钟", timed)
        if limit and request and int(request[1]) > int(limit[1]):
            fields.add("available_minutes")
    for clause in re.split(r"[，,。；;！!\n]", timed):
        if re.search(r"没(?:有)?时间|不到\s*\d+\s*分钟|\d+\.\d+\s*分钟|"
                     r"\d+\s*(?:分钟)?\s*(?:或(?:者)?|还是|到|至|~|～|[-–])\s*\d+\s*分钟", clause):
            fields.add("available_minutes")
        if re.search(r"不确定|没确定|待定|说不准|可能|也许|不知道|有没有|或者|还是\d", clause):
            if re.search(r"时间|分钟|多久", clause):
                fields.add("available_minutes")
            if re.search(r"搭档|球友|同伴", clause):
                fields.add("has_partner")
            if re.search(r"球场|场地|球馆", clause):
                fields.add("has_court")
    return fields


_KG = re.compile(r"(-?\d+(?:\.\d+)?)\s*(?:kg|公斤|千克)", re.I)
_INTAKE_DETAIL = re.compile(
    rf"(?:{NUTRITION_PLAN}|\d\s*(?:cm|厘米|岁)|增肌|减脂|保持体能|久坐(?:办公)?|经常走动|"
    r"体力工作|口味|清淡|家常|素食|过敏|忌口|每周\s*[一二两三四五六七\d]\s*[天次])$",
    re.I,
)


def _bare_body_weight(message):
    """Require a direct answer or a single standalone field in a list of intake facts."""
    # Split “175cm 70kg 30岁” like “175cm，70kg，30岁”, keeping “卧推 60kg” together.
    text = re.sub(r"(\d\s*(?:cm|厘米|岁|kg|公斤|千克))\s+(?=\d)", r"\1,", message, flags=re.I)
    fields = [s.strip() for s in re.split(r"[,，、。;；！!\n]", text) if s.strip()]
    candidates = []
    for i, field in enumerate(fields):
        if not (match := _KG.fullmatch(field)):
            continue
        # An adjacent “卧推” or “做了3组” can qualify the number on either side.
        neighbors = fields[max(0, i - 1):i] + fields[i + 1:i + 2]
        other = [s for s in neighbors if not _INTAKE_DETAIL.search(s)]
        if other:
            # In “175cm，70kg，卧推 60kg”, the exercise already has its own weight.
            if len(neighbors) != 2 or len(other) != 1:
                continue
            if not _KG.search(other[0]) or _KG.fullmatch(other[0]):
                continue
        candidates.append(match)
    return candidates[0] if len(candidates) == 1 else None


def _extract(message, *, allow_body_units=False):
    values, invalid, invalid_fields = {}, [], []
    numbers = {
        "height_cm": (r"身高\s*[:：]?\s*(-?\d+(?:\.\d+)?)", 100, 250, "身高应为 100–250 厘米"),
        "weight_kg": (r"体重\s*[:：]?\s*(-?\d+(?:\.\d+)?)", 25, 400, "体重应为 25–400 公斤"),
        "age": (r"(?:年龄\s*[:：]?\s*)?(-?\d+)\s*岁", 18, 100, "当前只支持 18–100 岁成年用户的普通运动计划"),
        "available_minutes": (r"(?<![\d.])(-?\d+)\s*分钟", 5, 180, "单次训练时长应为 5–180 分钟"),
        "days_per_week": (r"(?:每周|一周|周频率)\s*[:：]?\s*(-?\d+)\s*(?:天|次)", 1, 7, "每周训练频率应为 1–7 天"),
    }
    # A reported past workout must not become the budget for a new plan.
    timed = _normalize_time(message)
    if re.search(r"记录|打卡|练了\s*\d+|训练了\s*\d+", timed):
        minutes = r"(?:只有|只剩|剩下|可用|能练|改成|改为|控制在|安排)\s*(-?\d+)\s*分钟"
        numbers["available_minutes"] = (minutes, *numbers["available_minutes"][1:])
    if allow_body_units:
        # Explicit corrections take precedence over any unlabelled kilograms.
        numbers["height_cm"] = (r"身高\s*[:：]?\s*(-?\d+(?:\.\d+)?)|(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:cm|厘米)", 100, 250, "身高应为 100–250 厘米")
        numbers["weight_kg"] = (r"(?<!目标)体重\s*(?:是|为|改为|改成|[:：])?\s*(-?\d+(?:\.\d+)?)", *numbers["weight_kg"][1:])
    for field, (pattern, lower, upper, warning) in numbers.items():
        source = timed if field == "available_minutes" else message
        matches = list(re.finditer(pattern, source))
        if field == "weight_kg" and allow_body_units and not matches and (weight := _bare_body_weight(message)):
            matches = [weight]
        if field == "available_minutes" and len(matches) > 1:
            # Component durations do not replace the user's total time budget.
            matches = [m for m in matches if not re.search(
                r"(?:热身|拉伸|每组|组间|休息|放松|冷身)(?:占|用|做|留|安排)?\s*$", source[:m.start()])
                and not re.match(r"\s*(?:的|做|用于)?(?:热身|拉伸|休息|放松|冷身)", source[m.end():])]
        if matches:
            match = matches[-1]
            value = float(next(group for group in match.groups() if group is not None))
            # A labelled value in unsupported units must not become an apparent metric fact.
            suffix = match.string[match.end():].lstrip()
            if field == "height_cm" and suffix.startswith(("米", "m")) or field == "weight_kg" and suffix.startswith(("斤", "磅", "lb")):
                invalid.append(warning + "，请使用 cm 或 kg")
                invalid_fields.append(field)
            elif lower <= value <= upper:
                values[field] = int(value) if field not in {"weight_kg", "height_cm"} else value
            else:
                invalid.append(warning)
                invalid_fields.append(field)
    if match := re.search(r"(?:每周|一周|周频率)\s*[:：]?\s*([一二两三四五六七])\s*(?:天|次)", message):
        values["days_per_week"] = {"一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7}[match[1]]
    health_unknown = re.search(r"(?:不确定|不知道|是否|不清楚|有没有|不能确认|假设|如果|并非|不是)"
                               r"[^，,。；;！!？?]{0,8}(?:伤痛|受伤|伤病|疼痛|身体不适)|"
                               r"(?:无伤痛|无伤病|没有伤痛|没有受伤|没有伤病|没有疼痛|身体无不适)(?:吗|[?？])", message)
    if health_unknown:
        invalid_fields.append("injury_status")
    elif re.search(r"无伤痛|无伤病|没有伤痛|没有受伤|没有伤病|没有疼痛|身体无不适", message):
        values["injury_status"] = "无伤痛（用户自述）"
    elif re.search(r"(?:伤病|疼痛|受伤|不适|术后|康复)\s*[:：]", message):
        values["injury_status"] = message[:500]
    if re.search(r"过敏|忌口|不吃|不能吃|素食|只吃素|全素|纯素", message):
        values["restrictions"] = message[:500]
    if match := re.search(r"(?:口味|喜欢吃|喜欢的食材)\s*[:：]?\s*([^。；;\n]{1,160})", message):
        values["taste"] = match[1].strip()
    elif re.search(r"清淡|家常中餐|素食|低辣", message):
        values["taste"] = message[:300]
    if match := re.search(r"(?:日常活动|活动量)\s*[:：]?\s*([^。；;\n]{1,160})", message):
        values["activity"] = match[1].strip()
    elif match := re.search(r"久坐(?:办公)?|体力工作|经常走动|经常走路", message):
        values["activity"] = match[0]
    if match := re.search(r"目标(?:是|为)?\s*[:：，,]?\s*([^，,。；;！？!?\n]{1,160})", message):
        goal = match[1].strip(" ：:")
        if goal and not re.fullmatch(r"是|为|(?:还|暂时)?(?:没想好|不知道|不清楚|没有|未定)", goal):
            values["goal"] = goal
    elif match := re.search(r"减脂|增肌|减重|保持体能|保持体重|提升力量", message):
        values["goal"] = match[0]
    return values, invalid, invalid_fields


_HISTORICAL_LOAD = re.compile(
    r"(?:以前|之前|原来|过去|上次|曾经|停练前)[^，,。；;\n]{0,10}?"
    r"(?:推|举|拉|蹲)(?:过|到|了|的是|的|得动)?\s*(\d{1,3}(?:\.\d+)?\s*(?:kg|公斤|千克))", re.I)


def _return_context(message, request, prior, values):
    """Keep a historical performance separate from both profile weight and training load."""
    context = dict(prior.get("return_context", {}))
    if not (context or returning_to_training(message)):
        return None
    if re.search(r"不练|别练|取消|换练|改练", message):
        context.pop("topic", None)
    if request.get("topic"):
        context["topic"] = request["topic"]
    if match := _HISTORICAL_LOAD.search(message):
        context["historical_load"] = match[1]
    if returning_to_training(message):
        phrase = re.search(r"(?:慢慢|逐步)恢复", message)
        goal = values.get("goal") or (phrase[0] if phrase else "逐步恢复训练")
        if context.get("topic") and context["topic"] not in goal:
            goal += "（" + context["topic"] + "）"
        values["goal"] = goal
    elif "goal" in values and not request.get("topic"):
        return None  # An explicit replacement goal takes precedence.
    return {**context, "returning": True}


def prepare_workflow(store, message, intent, action, profile, *, request=None, knowledge_mode=None):
    """Return intake state or None. Persist the returned dict as run.workflow.

    Safety/record/knowledge requests interrupt intake. Only a relevant answer or
    explicit continuation resumes it, so unrelated questions keep their routing.
    """
    sport = profile["sport"]
    request = request or understand_request(message, sport)
    reset = bool(re.search(r"重新开始|换个计划|重新制定|新建|另做|再安排|再来一份|再给我一|"
                           r"新(?:的)?.{0,8}计划", message))
    # Consider the last pending draft, then use actual parsed changes below. A second
    # list of trigger words would silently lose conditions on e.g. 只剩一刻钟.
    revise = (not reset and action in (None, "plan") and request["task"] != "knowledge"
              and not training_focus(message)
              and (asks_for_revision(message) or not (asks_for_plan(message) or "制定" in message)))
    full_nutrition = bool(re.search(NUTRITION_PLAN, message))
    prefer = None
    returning = sport == "fitness" and returning_to_training(message)
    if returning and not full_nutrition and action != "meal":
        prefer = "training"
    elif full_nutrition or action == "meal" or re.search(r"体重|身高|[千公]斤|kg|厘米|cm|岁|口味|过敏|忌口|久坐|清淡", message, re.I):
        prefer = "nutrition"
    elif (intent in {"plan_create", "plan_adjust"} or action == "plan"
          or re.search(r"训练|器[械材]|徒手|场地|搭档|分钟|刻钟|小时|伤痛", message)):
        prefer = "training"
    pending = pending_workflow(store, sport, knowledge_mode, revise=bool(revise), prefer=prefer)
    pending_nutrition = bool(pending and pending["kind"] == "nutrition")
    values, invalid, invalid_fields = _extract(message, allow_body_units=full_nutrition or pending_nutrition)
    if intent in {"safety", "training_record"}:
        return None
    cancel = intent == "cancel_draft" or bool(re.search(r"先不做|不用制定|不做计划了|停止制定", message))
    if pending and cancel:
        return {**pending, "status": "cancelled", "missing": [], "questions": [],
                "answer": "已取消这次计划信息收集。你的训练档案没有被修改。"}
    if intent == "cancel_draft":
        return None
    if request['task'] == 'knowledge':
        return None
    if request['task'] == 'clarify' and action != 'plan' and intent not in {'plan_create', 'plan_adjust'}:
        return None
    topic = request.get("topic")
    if (not returning and request.get('goal') and topic not in equipment_set(topic)
            and (action == 'plan' or intent in {'plan_create', 'plan_adjust'})):
        values['goal'] = request['goal']
    # One-meal suggestions stay immediately usable; only a full personalised plan needs intake.
    single_meal = bool(re.search(r"吃什么|怎么吃|推荐.{0,8}(?:晚餐|午餐|早餐)|(?:早餐|午餐|晚餐).{0,8}(?:搭配|推荐)|搭配.{0,8}(?:早餐|午餐|晚餐)", message))
    # A reported load can keep intake open without replacing a known weight or clearing an error.
    ambiguous_weight = (pending_nutrition and intent == "sport_qa" and not request["task"]
                        and not single_meal and _KG.search(message) and not re.search(r"[?？]|吗|怎么|如何", message))
    if ((action == "meal" or single_meal) and action != "plan"
            and not full_nutrition and not (pending and (values or invalid or ambiguous_weight))):
        return None
    explicit_meal = full_nutrition
    explicit_training = action == "plan" or intent in {"plan_create", "plan_adjust"}
    availability, conflicts = _availability(message)
    # Choosing to practise alone constrains this plan, not the person's partner availability.
    if re.search(r"自己练", message) and not re.search(r"假如|如果|是否|不想自己练|自己练[吗呢？?]", message):
        availability["has_partner"] = False
    prior = pending.get("collected", {}) if pending and pending["kind"] == "training" and not reset else {}
    training_intake = pending and pending["kind"] == "training" and pending["status"] == "waiting_information"
    recovery = None
    if sport == "fitness" and not explicit_meal and (explicit_training or training_intake or prior):
        recovery = _return_context(message, request, pending if prior else {}, values)
    # Past lifts describe experience. They are not a list of equipment available today.
    equipment_text = _HISTORICAL_LOAD.sub("", message) if recovery else message
    gear = update_equipment(equipment_text, prior.get("equipment", profile.get("equipment", "")))
    uncertain = _uncertain_fields(message) | conflicts
    if gear.unresolved:
        uncertain.add("equipment")
    answers_training = bool(pending and pending["kind"] == "training" and (availability or gear.value or uncertain))
    if pending and pending["kind"] == "training":
        # A question about diet or an unrelated measurement must not rewrite a draft.
        training_keys = {"goal", "available_minutes", "days_per_week", "injury_status"}
        relevant_facts = training_keys.intersection(values) or training_keys.intersection(invalid_fields)
        if not (answers_training or relevant_facts or asks_for_revision(message)):
            if pending.get("status") == "ready" or (not explicit_training and (values or invalid)):
                pending = None
    no_more = pending and pending.get("status") == "waiting_information" and re.fullmatch(
        r"\s*(?:其他的?|别的|其余的?)?(?:暂时|都|也|就)?(?:没(?:有)?|无需|不用|不需要|不想)(?:什么|啥|别的|其他的?)?"
        r"(?:需要|要|再)?补充(?:的|了|的了)?[。！!\s]*", message)
    if no_more and training_intake and "equipment" in pending["missing"] and "equipment" not in uncertain:
        # No extra information is not a claim of ownership or medical clearance.
        # Use a version requiring nothing, keeping all other mandatory fields open.
        gear = update_equipment("徒手", "")
        answers_training = True
    relevant_answer = bool(pending and (values or invalid or answers_training or ambiguous_weight or no_more
                                        or re.search(r"继续|就这样|按上述|不知道|不清楚|不想提供", message)))
    if not (explicit_meal or explicit_training or relevant_answer):
        return None
    if relevant_answer and not explicit_meal and action != "plan" and not re.search(r"训练计划|训练安排|改成训练", message):
        kind = pending["kind"]
    else:
        kind = "nutrition" if explicit_meal else "training" if explicit_training else pending["kind"]
    if kind == "training":
        values.update(availability)
        if gear.value:
            values["equipment"] = gear.value
        invalid_fields.extend(uncertain)
    resume = pending and pending["kind"] == kind and not reset
    collected = dict(pending.get("collected", {})) if resume else {}
    sources = dict(pending.get("sources", {})) if resume else {}
    for field in ("goal", "available_minutes", "days_per_week", "level", "equipment", "height_cm", "weight_kg", "age", "activity", "restrictions", "taste", "injury_status"):
        if field == "goal" and profile.get(field) == "建立稳定训练习惯，改善基本技术":
            continue
        if field not in collected and profile.get(field) not in (None, ""):
            collected[field] = profile[field]
            sources[field] = "profile"
    if collected.get("restrictions") and values.get("restrictions"):
        parts = re.split(r"[；;]", collected["restrictions"]) + re.split(r"[；;]", values["restrictions"])
        values["restrictions"] = "；".join(dict.fromkeys(part.strip() for part in parts if part.strip()))
    collected.update(values)
    sources.update({key: "user_message" for key in values})
    unresolved = set(pending.get("invalid_fields", [])) if resume else set()
    unresolved.difference_update(values)
    unresolved.update(invalid_fields)
    for field in unresolved:
        collected.pop(field, None)
        sources.pop(field, None)
    required = ["goal", "height_cm", "weight_kg", "age", "activity", "restrictions", "taste"] if kind == "nutrition" else ["goal", "equipment", "injury_status"]
    required += sorted(unresolved - set(required))
    missing = [key for key in required if collected.get(key) in (None, "")]
    goal_question = {
        'badminton': '这次主要想练哪项羽毛球技术？例如高远球、后场步法或发球。',
        'basketball': '这次主要想改善哪项篮球技术？例如投篮、运球或防守。',
        'fitness': QUESTIONS['goal'],
    }[sport]
    questions = [goal_question if key == 'goal' else QUESTIONS[key] for key in missing[:3]]
    initial = pending.get("initial_request", message) if resume else message
    state = {
        "kind": kind, "status": "waiting_information" if missing or invalid else "ready", "sport": sport,
        "collected": collected, "sources": sources, "missing": missing, "questions": questions,
        "invalid": invalid, "invalid_fields": sorted(unresolved), "initial_request": initial, "resumed": bool(resume),
        "profile_overlay": {key: value for key, value in collected.items() if key in profile},
        "effective_message": initial + ("\n补充条件：" + message if resume else ""),
    }
    if kind == "training":
        if recovery:
            state["return_context"] = recovery
            state["effective_message"] += (
                "\n本次目标：" + collected.get("goal", "恢复训练") +
                "。按停练后重新适应来安排，既往重量只作历史背景，不据此指定负重或提供医疗康复处方。")
        if resume and pending.get("repeat_exercises"):
            state["repeat_exercises"] = pending["repeat_exercises"]
        # A time limit alone can trigger plan_adjust in the coarse router.
        # Preserve explicitly requested adjustments through the follow-up turns.
        previous = pending.get("plan_intent", "plan_create") if resume else "plan_create"
        if resume and pending.get("revision_of"):
            state["revision_of"] = pending["revision_of"]
        adjusting = intent == "plan_adjust" and asks_for_revision(message)
        state["plan_intent"] = "plan_adjust" if adjusting else previous
    if state["status"] == "waiting_information":
        labels = {"goal": "目标", "available_minutes": "单次时长", "days_per_week": "训练频率",
                  "equipment": "器材", "weight_kg": "体重", "height_cm": "身高", "age": "年龄",
                  "restrictions": "饮食限制", "taste": "口味", "activity": "活动量", "injury_status": "伤痛情况",
                  "has_court": "有场地" if collected.get("has_court") else "无场地",
                  "has_partner": "有搭档" if collected.get("has_partner") else "无搭档"}
        known = "、".join(labels[k] for k in collected if k in labels)
        if state.get("return_context") and collected.get("goal"):
            intro = f"这次按「{collected['goal']}」来安排。"
            if recovery.get("historical_load") and not resume:
                intro += f"之前的 {recovery['historical_load']} 只作为历史记录参考，不作为这次的起始重量。"
            state["answer"] = (intro + ("\n请先修正：" + "、".join(invalid) if invalid else "")
                               + "\n" + "\n".join(questions))
            return state
        state["answer"] = ("我会先核对条件，再制定" + ("饮食计划" if kind == "nutrition" else "训练计划") + "。" +
                           (f"已从档案或本次交流取得：{known}。" if known else "") +
                           ("\n请先修正：" + "；".join(invalid) if invalid else "") +
                           ("\n还需要确认：\n" + "\n".join(f"{i+1}. {q}" for i, q in enumerate(questions)) if questions else "") +
                           "\n这些补充只用于本次计划，不会直接改写你的训练档案。")
    return state
