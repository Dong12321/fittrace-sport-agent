"""Server-issued controls. A tap can fill open slots, never supply a profile or a plan."""
from copy import deepcopy
import math

from pydantic import Field

from .function_tools import SPORTS
from .models import KnowledgeMode, StrictModel
from .plan_limits import GYM_KIT, equipment_set


class Selection(StrictModel):
    knowledge_mode: KnowledgeMode = "rag"
    values: dict = Field(max_length=16)
    quick: bool = False
    adjust: bool = False


GOALS = {
    "fitness": ["逐步恢复训练", "提升力量", "增肌", "减脂", "保持体能"],
    "badminton": ["高远球", "后场步法", "发球", "网前球", "羽毛球基础"],
    "basketball": ["投篮", "运球", "上篮", "防守", "篮球基础"],
    "nutrition": ["均衡搭配", "保持体重", "减脂", "增肌", "保持体能"],
}
LABELS = {
    "goal": "本次目标", "equipment": "这次能用什么？", "injury_status": "目前有不适或医嘱限制吗？",
    "age": "年龄", "weight_kg": "体重", "height_cm": "身高", "activity": "日常活动量",
    "restrictions": "过敏和忌口", "taste": "饮食偏好", "available_minutes": "每次可用时间",
    "days_per_week": "每周训练天数", "has_court": "训练场地", "has_partner": "搭档",
}
NUMBERS = {
    "age": (18, 100, "岁", []), "height_cm": (100, 250, "cm", []), "weight_kg": (25, 400, "kg", []),
    "available_minutes": (5, 180, "分钟", [10, 15, 20, 30, 45, 60]),
    "days_per_week": (1, 7, "天", list(range(1, 8))),
}
PRESETS = {
    "injury_status": ["无伤痛", "有伤痛或医嘱限制"],
    "activity": ["久坐办公", "经常走动", "体力工作"],
    "restrictions": ["无过敏、无忌口", "不吃海鲜", "不吃蛋", "不喝牛奶", "不吃坚果"],
    "taste": ["家常中餐", "口味清淡", "低辣", "素食", "无特别偏好"],
    "has_court": ["有场地", "无场地"], "has_partner": ["有搭档", "自己练"],
}
GYM_OPTION = "健身房常用器械"
KITS = {
    "fitness": [GYM_OPTION, "徒手", "哑铃", "杠铃", "卧推凳", "弹力带", "壶铃", "单杠", "瑜伽垫",
                "深蹲架", "推胸机", "高位下拉机", "坐姿划船机", "腿举机", "腿弯举机", "跑步机"],
    "badminton": ["球拍和羽毛球", "球拍", "羽毛球", "徒手", "跳绳", "弹力带"],
    "basketball": ["篮球和篮球架", "篮球", "篮球架", "徒手", "跳绳", "弹力带"],
}


def _field(key, sport, meal):
    row = {"key": key, "label": LABELS[key], "type": "one"}
    if key in NUMBERS:
        low, high, unit, choices = NUMBERS[key]
        row.update(type="number", min=low, max=high, unit=unit, options=choices,
                   step=0.1 if key in ("height_cm", "weight_kg") else 1)
    elif key == "equipment":
        row.update(type="many", options=KITS[sport], exclusive=[KITS[sport][0], "徒手"],
                   hint=("常用器械含" + "、".join(GYM_KIT) + "。缺少其中几样可单选或多选。"
                         if sport == "fitness" else "按这次实际可用的器材选择，可多选。"))
    elif key == "goal":
        row.update(options=GOALS["nutrition" if meal else sport], custom=True)
    else:
        row.update(options=PRESETS[key])
        if key == "restrictions":
            row.update(type="many", exclusive=[PRESETS[key][0]], custom=True,
                       hint="可多选。有其他限制请填写具体食物。")
        if key == "taste":
            row.update(custom=True)
    return row


def _open_tasks(run):
    return [w for w in (run.get("workflow"), run.get("nutrition_workflow")) if w and (
        w["status"] == "waiting_information" or w.get("retry_field") == "equipment" and w["status"] == "blocked")]


def _recommendation(tasks, sport):
    defaults, origins, pending, optional, summary = {}, {}, [], [], []
    for task in tasks:
        rec = task.get("recommendation")
        if not rec or task.get("retry_field"):
            return None
        meal = task["kind"] == "nutrition"
        def field(key):
            return "nutrition_goal" if meal and key == "goal" and len(tasks) > 1 else key
        defaults.update({field(k): v for k, v in rec["defaults"].items()})
        origins.update({field(k): v for k, v in rec["origins"].items()})
        pending.extend(field(k) for k in rec["pending"])
        optional.extend(rec["optional"])
        known = {**task["collected"], **rec["defaults"]}
        if meal:
            line = ["三餐参考" if rec["optional"] else "饮食计划", known.get("goal"), known.get("taste")]
        else:
            equipment = known.get("equipment")
            if isinstance(equipment, list):
                equipment = "不依赖器械" if equipment == ["徒手"] else "、".join(equipment)
            line = [SPORTS[sport], known.get("goal"), equipment]
            if known.get("available_minutes"):
                line.append(f'{known["available_minutes"]} 分钟')
            if known.get("days_per_week"):
                line.append(f'每周 {known["days_per_week"]} 天')
        summary.append(" · ".join(str(v)[:38] for v in line if v))
    return {"defaults": defaults, "origins": origins, "pending": list(dict.fromkeys(pending)),
            "optional": optional, "lines": summary,
            "model": any(w["recommendation"]["mode"] == "model" for w in tasks)}


def adjustment(run):
    """A draft may be fine-tuned without restating the request or accepting it first."""
    draft, w = run.get("draft_plan"), run.get("workflow") or {}
    if not run.get("auto_prepare") or not draft or w.get("kind") != "training" or w.get("status") != "ready":
        return None
    sport, known = run["sport"], draft["constraints"]
    values = {"available_minutes": known["available_minutes"]}
    gear = known.get("equipment") or ""
    inventory = equipment_set(gear)
    options = KITS[sport]
    if sport == "fitness" and inventory == set(GYM_KIT):
        values["equipment"] = [GYM_OPTION]
    elif sport != "fitness" and inventory == equipment_set(options[0]):
        values["equipment"] = [options[0]]
    elif inventory and inventory <= set(options):
        values["equipment"] = sorted(inventory)
    elif not inventory and (not gear or "健身房" in gear or "徒手" in gear):
        values["equipment"] = ["徒手"]
    if sport != "fitness":
        for key in ("has_court", "has_partner"):
            values[key] = PRESETS[key][0 if known[key] else 1]
    return {"type": "form", "title": "调整本次训练", "summary": known.get("goal", "")[:60],
            "fields": [_field(k, sport, False) for k in values], "initial": values,
            "submit": "更新草稿", "note": "保留本次目标和限制。新草稿仍需确认采用。"}


def adjust_draft(run, values, profile):
    spec = adjustment(run)
    if not spec or set(values) != spec["initial"].keys():
        raise ValueError("请核对当前可调的条件。")
    original = run["context_snapshot"]["profile"]
    if profile != original:
        raise ValueError("档案已变化，请按新条件重新发起。")
    w = deepcopy(run["workflow"])
    changed = []
    for f in spec["fields"]:
        key = f["key"]
        value = _decode(f, values[key])
        if values[key] != spec["initial"][key]:
            w["collected"][key] = w["profile_overlay"][key] = value
            w["sources"][key] = "user_message"
            changed.append(key)
    if not changed:
        raise ValueError("请选择需要更改的条件。")
    w.update(revision_of=run["draft_plan"]["id"], plan_intent="plan_adjust", resumed=True, selected_fields=changed)
    w["effective_message"] = w["initial_request"] + "\n用户已在草稿上修改本次条件，以最新核对的条件为准。"
    if w.get("return_context"):
        w["effective_message"] += "停练前重量仅作背景，不据此推荐负重。"
    return w["initial_request"], "plan", {"training": w}


def describe(run):
    if run.get("status") == "failed" or run.get("intent") in ("safety", "cancel_draft"):
        return None
    tasks = _open_tasks(run)
    if tasks:
        sport = run["sport"]
        fields = {}
        for task in tasks:
            meal = task["kind"] == "nutrition"
            keys = [task["retry_field"]] if task.get("retry_field") else task["missing"]
            for key in keys:
                if key not in LABELS:
                    continue
                field = _field(key, sport, meal)
                if meal and key == "goal" and len(tasks) > 1:
                    field.update(key="nutrition_goal", label="饮食目标")
                fields[field["key"]] = field
            if not meal and sport != "fitness":
                for key in ("has_court", "has_partner"):
                    if key not in fields and key not in task["collected"]:
                        fields[key] = {**_field(key, sport, False), "optional": True}
        if not fields:
            return None
        training = next((w for w in tasks if w["kind"] == "training"), None)
        known = (training or tasks[0])["collected"]
        summary = [SPORTS[sport]] if training else []
        if "goal" not in fields and known.get("goal"):
            summary.append(known["goal"][:40])
        if training:
            for key, template in (("available_minutes", "每次{}分钟"), ("days_per_week", "每周{}天")):
                if key not in fields and training["profile_overlay"].get(key):
                    summary.append(template.format(training["profile_overlay"][key]))
        name = "训练和饮食" if len(tasks) > 1 else "训练" if training else "饮食"
        suggestion = _recommendation(tasks, sport)
        context = "。".join(text for task in tasks for text in task.get("invalid", []))
        if not context and training and training.get("check_reason"):
            context = training["check_reason"]
        if not context and training and training.get("return_context"):
            context = "先找回动作感觉，之前的负重只作参考。"
        return {**({"recommendation": suggestion} if suggestion else {}), "context": context,
                "type": "form", "title": f"确认这次的{name}条件", "summary": " · ".join(summary),
                "fields": list(fields.values()), "submit": f"生成{name}计划",
                "note": "只用于本次，训练计划确认采用后才生效。" if training else "只用于本次，不修改长期档案。"}
    if (run.get("auto_prepare") and run.get("intent") == "rule" and run.get("rule_proposal")
            and (run.get("links") or {}).get("rule") == run["run_id"]):
        return {"type": "rule", "title": "保存这条规则？" + run["rule_proposal"]["description"],
                "options": ["确认保存规则", "放弃修改"]}
    if run.get("intent") == "clarify" and not (run.get("tasks") and run["tasks"][0]["kind"] == "scope"):
        topic = (run.get("request_understanding") or {}).get("topic")
        if topic:
            return {"type": "choice", "title": f"想怎么了解「{topic}」？",
                    "options": ["看动作讲解", "安排专项训练", "找教学视频"]}
        return {"type": "choice", "title": "这次想做什么？",
                "options": ["安排训练", "搭配一餐", "制定饮食计划", "记录训练", "看训练趋势"]}
    for item in run.get("tool_results", []):
        result = item.get("result") or {}
        if item.get("name") == "get_training_trend" and result.get("status") == "ambiguous" and result.get("choices"):
            return {"type": "trend", "title": "想看哪个动作的趋势？", "options": result["choices"]}
    return None


def _decode(field, value):
    key, options = field["key"], field["options"]
    if field["type"] == "number":
        if type(value) in (int, float) and field["min"] <= value <= field["max"] and math.isfinite(value):
            if field["step"] != 1 and round(value, 1) == value:
                return value
            if int(value) == value:
                return int(value)
    elif field["type"] == "many":
        if isinstance(value, list) and 0 < len(value) <= len(options) + 1:
            if all(isinstance(v, str) and 0 < len(v.strip()) <= 80 for v in value):
                if len(value) > 1 and any(v in field["exclusive"] for v in value):
                    raise ValueError("互斥选项不能同时选择。")
                if key == "equipment" and all(v in options for v in value):
                    if value == [GYM_OPTION]:
                        return "健身房，" + "、".join(GYM_KIT)
                    return "、".join(dict.fromkeys(value))
                if key == "restrictions" and sum(v not in options for v in value) <= 1:
                    return "；".join(dict.fromkeys(v.strip() for v in value))
    elif isinstance(value, str) and (value in options or field.get("custom") and 0 < len(value.strip()) <= 80):
        if key in ("has_court", "has_partner"):
            return value == options[0]
        if key == "injury_status" and value == options[0]:
            return "无伤痛（用户自述）"
        return value.strip()
    raise ValueError("请检查「" + field["label"] + "」的取值。")


def finish_task(w, profile, values, *, quick):
    """Materialise a checked task. A recommendation may reduce needs, never grant permissions."""
    rec = w.get("recommendation") or {}
    collected, sources = w["collected"], w["sources"]
    meal = w["kind"] == "nutrition"
    defaults = rec.get("defaults", {})
    keys = [w.pop("retry_field")] if w.get("retry_field") else list(w["missing"])
    if not meal:
        keys.extend(k for k in ("has_partner", "has_court") if k in values and k not in keys)
    selected = []
    for key in keys:
        if quick and key in rec["optional"] and key not in values:
            w["general_menu"] = True
            continue
        raw = values.get(key, defaults.get(key) if quick else None)
        value = _decode(_field(key, profile["sport"], meal), raw)
        if key == "equipment" and "健身房" in collected.get("equipment", "") and "健身房" not in value:
            value = "健身房，" + value
        suggested = key in defaults and defaults[key] == raw
        if not suggested:
            selected.append(key)
            if key == "goal":
                rec.pop("approach", None)
        collected[key] = value
        sources[key] = rec["origins"][key] if suggested else "user_message"
    if rec:
        rec["pending"] = []
    if rec.get("approach"):
        w["effective_message"] += "\n建议侧重：" + rec["approach"] + "。只在符合本次目标和可用条件时采用。"
    if w.get("general_menu"):
        w["effective_message"] += "\n仅给通用三餐搭配示例，不估算个人能量或营养需求。"
    w.update(status="ready", missing=[], invalid_fields=[], invalid=[], questions=[], resumed=True,
             selected_fields=selected, profile_overlay={k: v for k, v in collected.items() if k in profile})
    w.pop("answer", None)


def answer_form(run, values, profile, *, quick=False):
    """Apply just the slots the server offered. Do not replay a command or a tool receipt."""
    from .intent import classify_by_rules

    spec = describe(run)
    if not spec or spec["type"] != "form":
        raise ValueError("这条消息没有待确认的条件。")
    fields = {f["key"]: f for f in spec["fields"]}
    if set(values) - fields.keys():
        raise ValueError("只能补充本次缺少的条件。")
    if quick and not spec.get("recommendation"):
        raise ValueError("这次需要核对完整条件。")
    if values.get("injury_status") == PRESETS["injury_status"][1]:
        return {"safety": True}
    snapshot = (run.get("context_snapshot") or {}).get("profile") or {}
    if any(key in snapshot and profile.get(key) != snapshot[key] for key in
           ("sport", "injury_status", "restrictions", "equipment", "has_partner", "has_court")):
        raise ValueError("档案已变化，请按新条件重新发起。")
    workflows = {}
    for task in _open_tasks(run):
        w = deepcopy(task)
        relevant = dict(values)
        if w["kind"] == "nutrition" and "nutrition_goal" in fields:
            relevant.pop("goal", None)
            if "nutrition_goal" in values:
                relevant["goal"] = values["nutrition_goal"]
        finish_task(w, profile, relevant, quick=quick)
        for key, value in profile.items():
            if w["sources"].get(key) == "profile" and value != w["collected"].get(key):
                raise ValueError("档案已变化，请按新条件重新发起。")
        for key in ("goal", "restrictions", "taste", "injury_status"):
            if value := w["collected"].get(key):
                risk = classify_by_rules(value)
                if risk and risk.primary_intent == "safety":
                    return {"safety": True}
        workflows[w["kind"]] = w
    return workflows


def compact_answer(run):
    """Keep receipts and unrelated results; suppress only the form's duplicate chat questions."""
    text = run["answer"]
    for w in _open_tasks(run):
        if w.get("answer"):
            text = text.replace(w["answer"], "", 1)
        elif w.get("retry_field"):
            text = "上次的动作需要额外器材，换一组可用条件就能继续。"
    if run.get("intent") == "clarify" or run.get("intent") == "rule" and run.get("rule_proposal"):
        return ""
    if any(t.get("kind") == "trend" and t.get("status") == "waiting_information" for t in run.get("tasks", [])):
        text = "\n".join(line for line in text.splitlines() if not line.startswith("你要看哪个动作？"))
    return text.strip()


def resolve(run, values, profile, *, quick=False):
    """Map an allowed tap to a bounded action. Never turn arbitrary labels into commands."""
    spec = describe(run)
    if not spec:
        raise ValueError("没有待选择的内容。")
    if spec["type"] == "form":
        filled = answer_form(run, values, profile, quick=quick)
        if filled.get("safety"):
            return "现在有伤痛或医嘱限制", None, None
        primary = filled.get("training") or filled["nutrition"]
        return primary["initial_request"], "plan" if "training" in filled else "meal", filled
    choice = values.get("choice")
    if set(values) != {"choice"} or choice not in spec["options"]:
        raise ValueError("请从当前选项中选择。")
    if spec["type"] == "rule":
        return "确认保存规则" if choice == "确认保存规则" else "取消这条规则", None, {"rule_choice": True}
    if spec["type"] == "trend":
        result = next(i for i in run["tool_results"] if i["name"] == "get_training_trend"
                      and choice in i["result"].get("choices", []))
        return "查看训练趋势", "trend", {"trend_choice": choice, "trend": result}
    topic = (run.get("request_understanding") or {}).get("topic") or ""
    return {
        "安排训练": ("帮我制定训练计划", "plan", None),
        "安排专项训练": ("安排一次训练", "plan", None),
        "看动作讲解": ("讲解动作", None, None),
        "找教学视频": ("找" + topic + "教学视频", "video", None),
        "搭配一餐": ("推荐一份训练后晚餐", "meal", None),
        "制定饮食计划": ("制定饮食计划", "meal", None),
        "记录训练": ("帮我记录训练", None, None),
        "看训练趋势": ("查看训练趋势", "trend", None),
    }[choice]
