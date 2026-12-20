"""A small, explicit set of preferences. Proposals belong to a conversation, saved rules to a sport."""
import re
from datetime import datetime, timedelta

from .coaching_workflow import _normalize_time

LABEL = {"weekday": "工作日", "weekend": "周末"}
PERIOD = r"工作日|平日|周一到周五|周末|双休日|每天|每次|单次"
RULE_PREFIX = r"(?:请|帮我|给我|把|我想)*(?:以后|今后|往后|每次都|记住|长期|设定规则|添加规则|新增规则|定个规则|取消|删除|解除)"
FOODS = r"鱼类?|海鲜|鸡肉|鸡胸肉|蛋类|鸡蛋|豆制品|豆腐|豆浆|豆类|大豆|米饭|糙米饭|面条|红薯|燕麦|面包|小麦|麸质|牛奶|花生"


def describe(values):
    items = [f"{label}每次训练最多 {values[key]} 分钟" for key, label in LABEL.items() if key in values]
    if values.get("foods"):
        items.append("配餐避开" + "、".join(values["foods"]))
    return "，".join(items) or "没有额外限制"


def _change(text, values):
    removal = bool(re.search(r"取消|删除|解除|不限|没限制", text))
    if re.search(PERIOD, text) and re.search(r"分钟|小时|刻钟|上限|限时|不限|时间限制", text):
        fields = ["weekday"] if re.search(r"工作日|平日|周一到周五", text) else ["weekend"] if re.search(r"周末|双休日", text) else list(LABEL)
        amounts = re.findall(r"(?<![\d.])(\d+)\s*分钟", _normalize_time(text))
        if removal and not amounts:
            for key in fields:
                values.pop(key, None)
            return True
        if not removal and len(amounts) == 1 and 5 <= int(amounts[0]) <= 180 and not re.search(r"最少|至少|不低于", text):
            values.update({key: int(amounts[0]) for key in fields})
            return True
    if match := re.fullmatch(r"(?:请|帮我|给我|把|我想|以后|今后|往后|记住|长期|我|配餐|都|取消|删除|解除|[：:])*"
                             r"(?:不吃|别放|避开|不要安排|别给我安排|不放)(" + FOODS + r")(?:的规则|这条规则)?", text):
        food = match[1]
        current = list(values.get("foods", []))
        if removal:
            current = [x for x in current if x != food]
        elif food not in current:
            current.append(food)
        if current:
            values["foods"] = current
        else:
            values.pop("foods", None)
        return True
    return False


def separate(store, sport, message, previous=None):
    """Keep a future rule out of the current plan. Do not silently approximate unknown rules."""
    pending = (previous or {}).get("rule_proposal")
    if pending and re.fullmatch(r"(?:还是|那)?(?:改成|改为|最多|换成).{1,8}(?:分钟|小时|刻钟)[吧。！! ]*", message):
        current = store.chat_rules(sport)
        changed = [key for key in LABEL if pending["values"].get(key) != current["values"].get(key)]
        if len(changed) == 1 and current["version"] == pending["version"] and not previous.get("draft_plan"):
            message = "以后" + LABEL[changed[0]] + "训练" + message
    if re.match(r"^(?:把)?(?:工作日|周末)(?:的)?(?:训练)?(?:时间|时长)?上限改[成为]", message):
        message = "以后" + message
    if not re.search(r"规则|上限|以后|今后|记住|往后|长期|时间限制", message):
        return message, None
    parts = [p.strip() for p in re.split(r"[，,。；;！!\n]|顺便|然后|同时|再帮我", message) if p.strip()]
    rest, changes, query = [], [], False
    for part in parts:
        if re.search(r"规则|时间上限", part) and re.search(r"我(?:的|有)|查|看看|看下|列出|有哪些", part) and not re.search(r"取消|删除|添加|修改|制定|怎么|如何|比赛", part):
            query = True
        elif ((re.match(RULE_PREFIX, part) and re.search(r"规则|上限|不吃|不放|配餐|避开|别放|别给我安排|时间限制|" + PERIOD, part))
              or (changes and re.match(PERIOD, part))):
            changes.append(part)
        else:
            rest.append(part)
    if not query and not changes:
        return message, None
    current = store.chat_rules(sport)
    values = dict(current["values"])
    row = {"kind": "rule", "status": "ok", "text": "这个专项的个人规则目前" +
           ("为" if values else "") + describe(values) + "。"}
    if changes:
        if not all(_change(part.replace(" ", ""), values) for part in changes):
            row.update(status="blocked", text="没有修改规则。目前能设置工作日或周末的训练时长上限（5–180 分钟），以及配餐中要避开的常见食材。")
        elif values != current["values"]:
            summary = describe(values)
            row.update(status="pending", proposal={"version": current["version"], "values": values, "description": summary},
                       text=f"拟将当前专项的规则改为「{summary}」。尚未保存，长期档案不变。可回复“确认保存规则”或“取消这条规则”。")
    return "，".join(rest), row


def period_for(message):
    if re.search("工作日|平日", message):
        return "weekday"
    if re.search("周末|双休日", message):
        return "weekend"
    if match := re.search(r"(?:周|星期)([一二三四五六日天])", message):
        return "weekend" if match[1] in "六日天" else "weekday"
    days = 2 if "后天" in message else 1 if re.search("明天|明早|明晚", message) else 0
    return "weekday" if (datetime.now().astimezone() + timedelta(days=days)).weekday() < 5 else "weekend"


def limit_training(workflow, message, values):
    period = period_for(message) if re.search(r"工作日|平日|周|星期|今天|明天|明早|明晚|后天", message) else period_for(workflow["initial_request"])
    workflow["rule_period"] = period
    ceiling = values.get(period)
    if ceiling and workflow["profile_overlay"].get("available_minutes", 0) > ceiling:
        workflow["profile_overlay"]["available_minutes"] = ceiling
        workflow["rule_notice"] = f"按已保存的{LABEL[period]}规则，这次最多 {ceiling} 分钟。"
