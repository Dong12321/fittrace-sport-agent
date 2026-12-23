"""Explicit replies to server-side proposals. A model never authorizes a write."""
import re

from .coaching_workflow import _normalize_time
from .conversation import anchored, link_turn
from .mcp_client import execute_confirmed_record
from .models import ToolConfirmation
from .record_details import measurements
from .store import Conflict

PLAN_YES = re.compile(r"(?:我|请)?确认(?:(?:采用|使用|启用|执行|接受|保存)?(?:刚才的?|当前的?)?(?:这|那)?(?:一?[个份套版]的?)?(?:训练计划|计划|训练草稿|计划草稿|草稿|训练安排)|采用训练)")
RECORD_YES = re.compile(r"(?:我|请)?确认(?:(?:保存|写入|提交|记录)(?:本次|这次|这条)?(?:训练记录|记录|训练|打卡)|记录|打卡)")
RECORD_NO = re.compile(r"(?:取消|别保存|不保存|放弃)(?:本次|这次|这条)?(?:训练记录|记录|打卡)")
ACK = re.compile(r"好的?|可以|行|确认|确认保存|就这样|没问题|可以的|嗯嗯?|是的?|就这么办")
DIFFICULTY = re.compile(r"(?:主观难度|难度|强度|体感|RPE)\s*(?:是|为|改成|改为|算)?\s*[:：]?\s*(\d+|[一二两三四五六七八九十])", re.I)
DURATION = re.compile(r"(?<![\d.])(\d+)\s*分钟")
NOTE = re.compile(r"(?:备注|感受|反馈)\s*(?:为|是)?\s*[:：]?\s*([^，,；;。\n]{1,300})")


def record_values(text):
    changes = {}
    if match := DURATION.search(_normalize_time(text)):
        amount = int(match[1])
        changes["minutes"] = amount if 1 <= amount <= 600 else None
    if match := DIFFICULTY.search(text):
        value = match[1].replace("两", "二")
        score = int(value) if value.isdigit() else " 一二三四五六七八九十".index(value)
        changes["difficulty"] = score if 1 <= score <= 10 else None
    if match := NOTE.search(text):
        changes["notes"] = match[1].strip()
    return changes


def plan_part(text):
    return "，".join(part for part in re.split(r"顺便|然后|同时|再帮我|[，,；;。]", text)
                     if not re.search(r"记录|打卡|练了|训练了|难度|备注", part))


def record_proposal(text, sport):
    report = re.split(r"顺便|然后|同时|再帮我|下次|明天|下一次|调整|安排", text)[0]
    if not record_values(report) and (last := re.search(r"(?:顺便|然后|同时|再帮我)(?:帮我)?(?:记录|登记|记一下|记下|打卡)(.+)", text)):
        report = last[1]
    try:
        details, description = measurements(report, sport)
    except ValueError as exc:
        return {"error": str(exc) + "本次没有保存。"}
    return {"name": "record_training_session", "status": "pending", "sport": sport,
            "minutes": None, "difficulty": None, "notes": "", **record_values(report),
            "details": details, "detail_summary": description}


def record_summary(item):
    known, missing = [], []
    if item.get("detail_summary"):
        known.append(item["detail_summary"])
    if item.get("minutes"):
        known.append(f"{item['minutes']} 分钟")
    else:
        missing.append("实际练了几分钟")
    if item.get("difficulty"):
        known.append(f"难度 {item['difficulty']}/10")
    else:
        missing.append("主观难度几分（1–10）")
    if item.get("notes"):
        known.append("备注为“" + item["notes"] + "”")
    prefix = ("、".join(known) + "。") if known else ""
    return prefix + "训练记录尚未保存。" + ("，".join(missing) + "？" if missing else
            "核对后回复“确认保存训练记录”，也可以说“取消记录”。")


def response(previous, kind, status, text, *, clear=(), **extra):
    return {"answer": text, "intent": kind, "tasks": [{"kind": kind, "status": status}],
            "status": status if status in {"waiting_information", "blocked", "cancelled", "failed"} else "completed",
            "links": link_turn({}, previous, carry=True, clear=clear), **extra}


def confirm_plan(store, previous, history):
    draft = (anchored(previous, "plan", history) or {}).get("draft_plan")
    if not draft:
        return response(previous, "plan", "blocked", "当前对话没有可采用的草稿，生效计划没有变化。")
    try:
        saved = store.confirm(draft["id"], draft["base_version"])
    except (KeyError, Conflict):
        return response(previous, "plan", "blocked", "这份草稿已失效或训练条件有变，没有采用。请按最新条件重新拟定。",
                        clear=["plan"])
    return response(previous, "plan", "confirmed", f"已采用这份 {saved['total_minutes']} 分钟训练计划。长期档案没有改变。",
                    clear=["plan"], applied_plan_id=saved["id"])


async def handle_record(store, previous, proposal, *, cancel=False, changes=None):
    item = (proposal or {}).get("tool_action") or {}
    if item.get("status") != "pending":
        return response(previous, "record", "blocked", "当前对话没有待确认的训练记录，未新增记录。", clear=["record"])
    run_id = proposal["run_id"]
    if cancel or changes:
        try:
            if cancel:
                store.resolve_training_tool(run_id, "cancel")
                return response(previous, "record", "cancelled", "已取消这次训练记录。",
                                clear=["record"], record_reply_to=run_id)
            item = store.edit_training_proposal(run_id, changes)
        except (KeyError, Conflict):
            return response(previous, "record", "blocked", "这条记录的状态有变，请重新核对。", clear=["record"])
    if changes or not item.get("minutes") or not item.get("difficulty"):
        return response(previous, "record", "waiting_information", record_summary(item))
    values = ToolConfirmation(minutes=item["minutes"], difficulty=item["difficulty"], notes=item.get("notes", "")).model_dump()
    try:
        receipt = await execute_confirmed_record(str(store.path), store.user_id, run_id, values)
        action = (receipt.get("run") or {}).get("tool_action") or {}
        if (action.get("status") == "executed" and action.get("session_id")
                and action.get("confirmed_values") == values):
            return response(previous, "record", "confirmed",
                            f"训练已记录，共 {values['minutes']} 分钟，主观难度 {values['difficulty']}/10。",
                            clear=["record"], record_reply_to=run_id)
    except Exception:
        # The transport may fail after commit. Never insert again under a new key.
        pass
    return response(previous, "record", "failed", "未收到保存结果，无法确认是否写入。可以先问“上次我练了多久”，或重试确认。")


def split_confirmation_and_query(message):
    """Only allow an independent, read-only second clause. Conditions never authorize a write."""
    pair = re.split(r"[，,。；;]\s*(?:顺便|顺带|然后|同时|再)\s*", message, maxsplit=1)
    if len(pair) == 2 and PLAN_YES.fullmatch(pair[0].strip()) and re.fullmatch(
            r"(?:帮我|给我)?(?:查(?:一下|下|看)?|看看|看一下|看下|调出)(?:我|我的)?"
            r"(?:上次的?|最近的?|本周的?|这周的?)?(?:训练记录|训练情况|训练档案|档案|训练目标|器材|装备库)[吧。！! ]*", pair[1]):
        return pair[0], pair[1]
    return None, message


async def handle_reply(store, message, history, reply_to=None):
    if re.fullmatch(r"(?:多谢|谢谢|谢了|感谢)[你啦啊。！! ]*", message.strip()):
        return response(history[0] if history else {}, "acknowledgement", "ok", "不客气。想调整时接着说就好。")
    """Only a complete, unambiguous user turn can commit the referenced version."""
    text = re.sub(r"\s+", "", message).rstrip("。！!，,")
    previous = history[0] if history else {}
    refs = previous.get("links", {})
    confirm = PLAN_YES.fullmatch(text)
    save = RECORD_YES.fullmatch(text)
    cancel = RECORD_NO.fullmatch(text)
    pending = anchored(previous, "record", history)
    changes = {}
    corrected = re.sub(r"^(?:(?:刚才|我)?说错了|不对|改一下|其实|应该是|更正)[，, ]*", "", text)
    if pending and (NOTE.fullmatch(text) or re.fullmatch(
            r"(?:记录|一共|共|总共|这次|刚才|主观难度|难度|强度|RPE|体感|实际|时长|练了|改成|改为|是|为|[:：，,、。]|[一二三四五六七八九十两半个小时分钟\d/])+", corrected, re.I)):
        changes = record_values(message)
        if "plan" in refs and not re.search(r"记录|实际|练了|难度|体感|备注|感受|反馈", text):
            changes = {}
    rule_yes = re.fullmatch(r"确认(?:保存|采用|启用)(?:这条|这些|本次的)?(?:个人)?规则", text)
    rule_no = re.fullmatch(r"(?:取消|不保存|不要保存|放弃)(?:这条|这些|本次的)?(?:个人)?规则", text)
    if not (confirm or save or cancel or changes or rule_yes or rule_no or (refs and ACK.fullmatch(text))):
        return None
    if reply_to is not None and reply_to != previous.get("run_id"):
        return response(previous, "clarify", "blocked", "当前对话已经更新。请先核对最新内容，本次没有执行操作。")
    if rule_yes or rule_no:
        source = anchored(previous, "rule", history)
        if not source or not source.get("rule_proposal"):
            return response(previous, "rule", "blocked", "没有待确认的规则，已保存的规则不变。")
        if rule_no:
            return response(previous, "rule", "cancelled", "已放弃这次修改，原规则不变。", clear=["rule"])
        try:
            saved = store.confirm_rule(source["run_id"], source["sport"], source["knowledge_mode"])
        except Conflict:
            return response(previous, "rule", "blocked", "个人规则已更新，本次没有覆盖。可以先问“我的规则有哪些”。", clear=["rule"])
        return response(previous, "rule", "confirmed", "当前专项的规则已保存，" + saved + "。长期档案没有改变。", clear=["rule"])
    if confirm:
        return confirm_plan(store, previous, history)
    if save or cancel or changes:
        return await handle_record(store, previous, pending, cancel=bool(cancel), changes=changes)
    options = []
    if "rule" in refs:
        options.append("确认保存规则")
    if "plan" in refs and (anchored(previous, "plan", history) or {}).get("draft_plan"):
        options.append("确认采用这份计划")
    if pending and (pending.get("tool_action") or {}).get("status") == "pending":
        options.append("确认保存训练记录")
    if options:
        return response(previous, "clarify", "waiting_information",
                        "还没有执行操作。核对后请明确回复“" + "”或“".join(options) + "”。")
    return None
