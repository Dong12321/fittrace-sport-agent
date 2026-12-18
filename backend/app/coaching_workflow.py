"""Owner-scoped coaching intake. Collected facts are proposals, never profile writes."""
import re
from .understanding import understand_request

NUTRITION_PLAN = r"饮食计划|饮食方案|(?:一周|七天|7天|每日|每天|全天).{0,8}(?:食谱|配餐|饮食)|(?:减脂|增肌).{0,6}食谱"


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
    "days_per_week": "每周计划练几天？请填写 1–7 天。",
}


def pending_workflow(store, sport, knowledge_mode=None):
    # Only the newest same-sport turn may resume an intake: no stale goal resurrection.
    previous = next((r for r in store.runs() if r.get("sport") == sport
                     and (knowledge_mode is None or r.get('knowledge_mode', 'rag') == knowledge_mode)), None)
    if previous and (previous.get("workflow") or {}).get("status") == "waiting_information":
        return previous["workflow"]
    return None


def _extract(message, *, allow_body_units=False):
    values, invalid, invalid_fields = {}, [], []
    numbers = {
        "height_cm": (r"身高\s*[:：]?\s*(-?\d+(?:\.\d+)?)", 100, 250, "身高应为 100–250 厘米"),
        "weight_kg": (r"体重\s*[:：]?\s*(-?\d+(?:\.\d+)?)", 25, 400, "体重应为 25–400 公斤"),
        "age": (r"(?:年龄\s*[:：]?\s*)?(-?\d+)\s*岁", 18, 100, "当前只支持 18–100 岁成年用户的普通运动计划"),
        "available_minutes": (r"(-?\d+)\s*分钟", 5, 180, "单次训练时长应为 5–180 分钟"),
        "days_per_week": (r"(?:每周|一周|周频率)\s*[:：]?\s*(-?\d+)\s*(?:天|次)", 1, 7, "每周训练频率应为 1–7 天"),
    }
    if allow_body_units:
        # Units are required for bare measurements; exercise loads are never body weight.
        numbers["height_cm"] = (r"身高\s*[:：]?\s*(-?\d+(?:\.\d+)?)|(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:cm|厘米)", 100, 250, "身高应为 100–250 厘米")
        numbers["weight_kg"] = (r"体重\s*[:：]?\s*(-?\d+(?:\.\d+)?)|(?<![\w.])(-?\d+(?:\.\d+)?)\s*(?:kg|公斤)(?![\w])", 25, 400, "体重应为 25–400 公斤")
    for field, (pattern, lower, upper, warning) in numbers.items():
        matches = list(re.finditer(pattern, message))
        if matches:
            match = matches[-1]
            value = float(next(group for group in match.groups() if group is not None))
            # A labelled value in unsupported units must not become an apparent metric fact.
            suffix = message[match.end():].lstrip()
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
    if re.search(r"无伤痛|无伤病|没有伤痛|没有受伤|没有伤病|没有疼痛|身体无不适", message):
        values["injury_status"] = "无伤痛（用户自述）"
    elif re.search(r"(?:伤病|疼痛|受伤|不适|术后|康复)\s*[:：]", message):
        values["injury_status"] = message[:500]
    if re.search(r"过敏|忌口|不吃|不能吃|素食|只吃素|全素|纯素", message):
        values["restrictions"] = message[:500]
    if match := re.search(r"(?:口味|喜欢吃|喜欢的食材)\s*[:：]?\s*([^。；;\n]{1,160})", message):
        values["taste"] = match[1].strip()
    elif re.search(r"清淡|家常中餐|素食|低辣", message):
        values["taste"] = message[:300]
    if match := re.search(r"(?:器材|器械|训练地点)\s*[:：]?\s*([^。；;\n]{1,160})", message):
        values["equipment"] = match[1].strip()
    elif match := re.search(r"(?:健身房|家里徒手|在家徒手|只有哑铃|有哑铃|自重训练)", message):
        values["equipment"] = match[0]
    if match := re.search(r"(?:日常活动|活动量)\s*[:：]?\s*([^。；;\n]{1,160})", message):
        values["activity"] = match[1].strip()
    elif match := re.search(r"久坐(?:办公)?|体力工作|经常走动|经常走路", message):
        values["activity"] = match[0]
    if match := re.search(r"目标(?:是|为)?\s*[:：]?\s*([^，,。；;\n]{1,160})", message):
        values["goal"] = match[1].strip()
    elif match := re.search(r"减脂|增肌|减重|保持体能|保持体重|提升力量", message):
        values["goal"] = match[0]
    return values, invalid, invalid_fields


def prepare_workflow(store, message, intent, action, profile, *, request=None, knowledge_mode=None):
    """Return intake state or None. Persist the returned dict as run.workflow.

    Safety/record/knowledge requests interrupt intake. Only a relevant answer or
    explicit continuation resumes it, so unrelated questions keep their routing.
    """
    sport = profile["sport"]
    pending = pending_workflow(store, sport, knowledge_mode)
    request = request or understand_request(message, sport)
    full_nutrition = bool(re.search(NUTRITION_PLAN, message))
    values, invalid, invalid_fields = _extract(message, allow_body_units=full_nutrition or bool(pending and pending.get("kind") == "nutrition"))
    cancel = bool(re.search(r"取消|先不做|不用制定|不做计划了|停止制定", message))
    if pending and cancel:
        return {**pending, "status": "cancelled", "missing": [], "questions": [],
                "answer": "已取消这次计划信息收集。你的训练档案没有被修改。"}
    if intent in {"safety", "training_record", "cancel_draft"}:
        return None
    if request['task'] in {'knowledge', 'clarify'} and action != 'plan' and intent not in {'plan_create', 'plan_adjust'}:
        return None
    if request.get('goal') and (action == 'plan' or intent in {'plan_create', 'plan_adjust'}):
        values['goal'] = request['goal']
    # One-meal suggestions stay immediately usable; only a full personalised plan needs intake.
    meal_utility = action == "meal" or bool(re.search(r"吃什么|怎么吃|推荐.{0,8}(?:晚餐|午餐|早餐)|(?:早餐|午餐|晚餐).{0,8}(?:搭配|推荐)|搭配.{0,8}(?:早餐|午餐|晚餐)", message))
    if meal_utility and not full_nutrition and not (pending and (values or invalid)):
        return None
    explicit_meal = full_nutrition
    explicit_training = action == "plan" or intent in {"plan_create", "plan_adjust"}
    relevant_answer = bool(pending and (values or invalid or re.search(r"继续|就这样|按上述|不知道|不清楚|不想提供", message)))
    if not (explicit_meal or explicit_training or relevant_answer):
        return None
    if relevant_answer and not explicit_meal and action != "plan" and not re.search(r"训练计划|训练安排|改成训练", message):
        kind = pending["kind"]
    else:
        kind = "nutrition" if explicit_meal else "training" if explicit_training else pending["kind"]
    resume = pending and pending["kind"] == kind and not re.search(r"重新开始|换个计划|重新制定", message)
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
    if state["status"] == "waiting_information":
        known = "、".join({"goal": "目标", "available_minutes": "单次时长", "days_per_week": "训练频率", "equipment": "器材", "weight_kg": "体重", "height_cm": "身高", "age": "年龄", "restrictions": "饮食限制", "taste": "口味", "activity": "活动量", "injury_status": "伤痛情况"}[k] for k in collected if k != "level")
        state["answer"] = ("我会先核对条件，再制定" + ("饮食计划" if kind == "nutrition" else "训练计划") + "。" +
                           (f"已从档案或本次交流取得：{known}。" if known else "") +
                           ("\n请先修正：" + "；".join(invalid) if invalid else "") +
                           ("\n还需要确认：\n" + "\n".join(f"{i+1}. {q}" for i, q in enumerate(questions)) if questions else "") +
                           "\n这些补充只用于本次计划，不会直接改写你的训练档案。")
    return state
