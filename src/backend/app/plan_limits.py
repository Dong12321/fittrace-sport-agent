"""Server-side training constraints. The planner proposes actions, never permissions."""
import re
from dataclasses import dataclass


class PlanLimitError(ValueError):
    """The proposed activity cannot be done under the confirmed conditions."""


class EquipmentLimitError(PlanLimitError):
    """No permission to use one or more dependencies of this proposal."""


# An explicit selection, never implied by the word 健身房 alone.
GYM_KIT = ("哑铃", "杠铃", "卧推凳", "推胸机", "坐姿划船机", "高位下拉机", "腿举机", "腿弯举机")
_FULL_GYM = re.compile(
    r"(?:常用)?(?:器材|器械|设备)(?:健身房)?(?:基本|全部|一应)?(?:都有|齐全|都能用|都可用|一应俱全)"
    r"|健身房(?:里|的)?(?:什么|啥|常用的|常规的)?都(?:有|能用|可用)")
_GYM_NEGATION = re.compile(r"不全|未必|并非|不是|除|不含|缺|不齐|没|不用|不想|别用|不去|不在|只有|只用|仅有|吗|坏|不可用|用不了|不能用|[?？]")


# Canonicalise inventory and action text with the same vocabulary. Do not infer
# that a gym has a given machine or that a skill name proves ownership.
_ALIASES = {
    "羽毛球拍": "球拍", "球拍": "球拍", "哑铃": "哑铃", "杠铃": "杠铃", "杠铃片": "杠铃片",
    "哑铃凳": "卧推凳", "平板凳": "卧推凳", "平凳": "卧推凳",
    "器械推胸": "推胸机", "坐姿推胸机": "推胸机", "推胸机": "推胸机",
    "器械髋伸机": "髋伸机", "髋伸机": "髋伸机", "腿举机": "腿举机", "腿弯举机": "腿弯举机",
    "坐姿划船机": "坐姿划船机", "高位下拉机": "高位下拉机",
    "卧推凳": "卧推凳", "训练凳": "卧推凳", "健身凳": "卧推凳", "壶铃": "壶铃",
    "弹力带": "弹力带", "阻力带": "弹力带", "拉力带": "弹力带", "弹力绳": "弹力带",
    "瑜伽垫": "瑜伽垫", "健身垫": "瑜伽垫", "跳绳": "跳绳", "单杠": "单杠",
    "双杠": "双杠", "拉力器": "拉力器", "跑步机": "跑步机", "划船机": "划船机",
    "深蹲架": "深蹲架", "史密斯机": "史密斯机", "龙门架": "龙门架", "健身球": "健身球",
    "泡沫轴": "泡沫轴", "健腹轮": "健腹轮", "药球": "药球", "战绳": "战绳",
    "动感单车": "动感单车", "椭圆机": "椭圆机", "篮球架": "篮球架", "球筐": "篮球架",
    "篮球": "篮球", "羽毛球": "羽毛球", "瑜伽砖": "瑜伽砖", "平衡垫": "平衡垫",
}
_ITEM = re.compile("|".join(sorted(_ALIASES, key=len, reverse=True)))
_BALL = {"篮球", "羽毛球"}
_JOIN = re.compile(r"[\s、和或跟及与]+")
_FREE = re.compile(
    r"徒手|自重(?:训练|练习)?|(?:没(?:有|带)?|不带|不需要|不(?:想|能|要)?(?:使)?用|无[需须]?)(?:任何|可用的?|其他)?(?:器材|器械|装备)"
    r"|(?:器材|器械)(?:暂时|今天|都|全|一个也)*(?:没(?:有|带)|用不了)"
)
_UNCERTAIN = re.compile(r"不确定|没确定|待定|不知道|说不准|可能|也许|有没有|是否|能不能|不一定|没说过|假如|如果|假设")
_CORRECTION = re.compile(r"改成|改为|改用|更正|现在|刚刚?|其实|后来|换成|说错|确认了|不过|最终|还是用")
_NEGATED = re.compile(
    r"(?:没(?:有|带|拿到)?|无[需须]?|不(?:想|能|要|可|必|需要)?(?:再|使)?用?|别用|去掉|排除|避免|禁止使用)"
    r"(?:带|使用|借到|拿|任何|一对|一副|用|再|的|\s)*$"
)
_NOT_AVAILABLE = re.compile(r"^(?:都|暂时|今天|已经)*(?:没有|没带|没了|坏了|借不到|不能用|不可用|用不了|不在|不需要|不用)")
_PRESENT = re.compile(r"可用|有|带了|拿到|找到|借到|换成|改成|改用|只用|器[材械]|装备|提供|备了|手边|配备")
_EXCLUSIVE = re.compile(r"只有|只[能可]?(?:用|带|拿)|仅有|换成|改用|改成|改为|器[材械]\s*(?:是|为|[：:])")
_LABEL = re.compile(r"(?:器材|器械|训练地点|可用装备)\s*(?:是|为|有|[：:])?\s*(.+)")
_SPLIT = re.compile(r"[，,。；;！!\n]|但是|不过|然后")


def mentions_equipment(text):
    return bool(_ITEM.search(text) or _FREE.search(text) or re.search(r"器[材械]|训练地点|健身房", text))


def _mentions(clause, *, action=False):
    """Apply negation on either side to the whole list, e.g. 哑铃和杠铃都没带."""
    matches = list(_ITEM.finditer(clause))
    start = last = 0
    for i, match in enumerate(matches):
        if i+1 < len(matches) and _JOIN.fullmatch(clause[match.end():matches[i+1].start()]):
            continue
        lead, tail = clause[last:matches[start].start()], clause[match.end():]
        excluded = bool(_NEGATED.search(lead) or _NOT_AVAILABLE.match(tail))
        for item in matches[start:i+1]:
            name = _ALIASES[item[0]]
            # 篮球训练 and 羽毛球场 mention a sport, not an object in somebody's hands.
            if name in _BALL and not excluded:
                if re.match(r"场|馆|课|运动|计划|技术|训练|内容|基本|专项|教学|动作", clause[item.end():]):
                    continue
                if action and not re.search(r"拿|握|用|带|持|备|取|传|接|拍|投|借|配|需要", lead):
                    continue
                if not action and lead and not re.search(r"(?:有|带|拿|持|借到|买|换成|为|是|用|[：:])(?:了|着|一个|一只|一筒|\s)*$", lead):
                    continue
            yield name, excluded
        start, last = i+1, match.end()


def _full_gym(text):
    # Time away and "没有伤痛" do not negate an explicit inventory in the next clause.
    relevant = "，".join(c for c in _SPLIT.split(text)
                        if mentions_equipment(c) or re.search(r"设备|缺|坏|只用|只有|除外|例外|不齐", c))
    return bool(_FULL_GYM.search(relevant) and not (_GYM_NEGATION.search(relevant)
                or _UNCERTAIN.search(relevant) or _FREE.search(relevant)))


def equipment_set(text):
    available = set()
    if text and "健身房" in text and _full_gym(text):
        available.update(GYM_KIT)
    for clause in _SPLIT.split(text or ""):
        for item, excluded in _mentions(clause):
            if excluded:
                available.discard(item)
            else:
                available.add(item)
    return available


@dataclass(frozen=True)
class GearUpdate:
    value: str | None = None
    unresolved: bool = False


def update_equipment(message, prior):
    """None means no change. A partial exclusion never becomes a grant."""
    known = equipment_set(prior)
    initial = set(known)
    if ("健身房" in message or "健身房" in (prior or "")) and _full_gym(message):
        known.update(GYM_KIT)
        return GearUpdate("健身房，" + "、".join(sorted(known)))
    gym = False
    touched, yes, no = False, set(), set()
    free = bool(_FREE.search(prior or "")) and not known
    for clause in _SPLIT.split(message):
        text = clause.strip(" \t?？")
        mentions = list(_mentions(text))
        body_only = bool(_FREE.search(text))
        if not (mentions or body_only or re.search("器械|器材|健身房|训练地点", text)):
            continue
        if _UNCERTAIN.search(text):
            return GearUpdate(unresolved=True)
        if "健身房" in text and not re.search(r"没|不|无", text):
            gym = True
        if "在家" in text or "家里" in text:
            gym = False
        if _CORRECTION.search(text):
            yes.clear()
            no.clear()
        if body_only:
            if re.search(r"不要徒手|不想徒手|不能徒手", text):
                return GearUpdate(unresolved=True)
            known.clear()
            free = touched = True
        bare = bool(re.fullmatch(r"(?:[\s和与、及]|还有|一对|一副|只有|一个)*", _ITEM.sub("", text)))
        positive = bool(_PRESENT.search(text) or bare)
        if mentions and _EXCLUSIVE.search(text) and any(not negative for _, negative in mentions):
            known.clear()
        for item, excluded in mentions:
            if excluded:
                no.add(item)
                known.discard(item)
            elif positive and (not body_only or _LABEL.search(text)):
                yes.add(item)
                known.add(item)
                free = False
            else:
                continue
            touched = True
        if yes & no:
            return GearUpdate(unresolved=True)
        if not mentions and not body_only:
            # Keep explicit free-text inventories (e.g. a specialist device).
            label = _LABEL.search(text)
            if label and "健身房" not in text and not re.search(r"没|不|无|缺|尚未", text):
                return GearUpdate(label[1].strip()[:160])
    # A location can precede or follow an explicit inventory in the same reply.
    # Never let it hide a later exclusion, or infer a machine from the venue.
    if not touched:
        return GearUpdate("健身房" if gym else None)
    location = "健身房，" if gym or ("健身房" in (prior or "") and not re.search(r"在家|家里|不去健身房", message)) else ""
    if known:
        return GearUpdate(location + "、".join(sorted(known)))
    if free or initial and no:
        return GearUpdate(location + "徒手")
    return GearUpdate(unresolved=True)


def _required(block):
    items = set()
    for name in block.get("required_equipment", []):
        name = name.strip()
        if name and name not in {"徒手", "无", "自重"}:
            # All alternatives must describe the same item to count as one.
            names = {_ALIASES.get(term, term) for term in re.split(r"\s*(?:或|/)\s*", name)}
            items.update(names)
    for part in (block.get("name", ""), block.get("instructions", "")):
        for clause in _SPLIT.split(part):
            items.update(item for item, negative in _mentions(clause, action=True) if not negative)
    return items


def check_equipment(block, limits, *, temporary=()):
    missing = _required(block) - equipment_set(limits.get("equipment")) - set(temporary)
    if missing:
        raise EquipmentLimitError("动作需要未确认的器材（" + "、".join(sorted(missing)) + "），未保存计划。")


def dependencies(block):
    """Do not rely on a generator that omitted a required court or partner flag."""
    partner = bool(block.get("requires_partner"))
    court = bool(block.get("requires_court"))
    for part in (block.get("name", ""), block.get("instructions", "")):
        for clause in re.split(r"[，,。；;！!\n]|但|不过|然后|同时", part):
            # Negation applies to the dependency it modifies, not to every other action.
            text = re.sub(r"(?:无需|不用|不要求|不需要|不依赖|没有|不去|不用去)"
                          r"(?:到|在|有|和|与)?(?:搭档|同伴|球友|队友|双人练习|双打|球场|场地|球馆|场上练习)", "", clause)
            partner |= bool(re.search(r"双人(?:对练|练习|配合|传球)|两人(?:对练|配合|互传)|双打|"
                                      r"(?:请|让|由|需要|找|和|与)(?:搭档|队友|球友|同伴)", text))
            court |= bool(re.search(r"场上(?:练习|对练|基本)|(?:到|在|去|需要)(?:羽毛球场|篮球场|球场|球馆)|场地?内|全场对抗", text))
    return partner, court


def check_block(block, limits, *, temporary=(), temporary_equipment=()):
    partner, court = dependencies(block)
    if partner and not (limits["has_partner"] or "has_partner" in temporary):
        raise PlanLimitError("搭档条件不满足，未保存计划。")
    if court and not (limits["has_court"] or "has_court" in temporary):
        raise PlanLimitError("场地条件不满足，未保存计划。")
    check_equipment(block, limits, temporary=temporary_equipment)
