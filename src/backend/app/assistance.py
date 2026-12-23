"""Let the coach choose a session design. Only the user can attest to personal facts."""
import asyncio
from datetime import datetime, timezone, timedelta
import re
from decimal import Decimal

from . import providers
from .interactions import GOALS, PRESETS, finish_task


APPROACHES = {
    "fitness": ["轻量全身练习", "恢复动作熟悉度", "基础力量练习", "活动与放松"],
    "basketball": ["移动与重心控制", "投篮动作分解", "控球基础", "防守脚步"],
    "badminton": ["启动与回位", "挥拍动作分解", "步法基础", "网前动作分解"],
}
GENERAL = {"fitness": "保持体能", "badminton": "羽毛球基础", "basketball": "篮球基础",
           "nutrition": "均衡搭配"}
BODY = {"age", "weight_kg", "height_cm", "activity"}
PERSONAL = re.compile(r"个性化|定制|按.{0,8}(?:身高|体重|身体数据)|热量|卡路里|能量缺口|宏量|精确|克数|蛋白质.{0,4}(?:克|量)")
REQUIRES_GEAR = re.compile(r"(?:只|必须|一定要|需要)(?:能|允许|想|做|练|使用|用)?.{0,5}(?:器械|器材|杠铃|哑铃|球拍|篮球)|(?:不要|不做|不想|拒绝|不能)徒手")
ACTIVITY = {
    "久坐办公": r"坐办公室|办公室.{0,10}(?:一坐|坐着)|整天坐|坐.{0,5}一天|上班.{0,8}坐着|基本不动",
    "经常走动": r"一天走|来回走|走来走去|经常步行|经常走路|每天步行",
    "体力工作": r"干体力活|搬货|干重活|搬运工",
}


def normalize_measurements(message):
    """Convert explicitly labelled measurements, never a lift, a target or a guessed value."""
    if re.search(r"目标体重|曾经|以前体重|过去体重|之前体重|想减到|如果|假如|假设|不确定|别人|朋友|家人", message):
        return message
    if message.count("体重") > 1 or message.count("身高") > 1:
        return message
    message = re.sub(r"身高\s*(?:是|为|[:：])?\s*([12]\.\d{1,3})\s*(?:米|m\b)",
                     lambda m: f"身高{Decimal(m[1]) * 100:g}cm", message)
    message = re.sub(r"体重\s*(?:是|为|[:：])?\s*(\d{2,3})\s*斤",
                     lambda m: f"体重{Decimal(m[1]) / 2:g}kg", message)
    digits = "零一二三四五六七八九"
    def height(m):
        return f"身高{digits.index(m[1])}{digits.index(m[2])}{digits.index(m[3] or '零')}cm"
    def age(m):
        value = 10 * digits.index((m[1] or "一").replace("两", "二")) + digits.index(m[2] or "零")
        return f"{value}岁"
    message = re.sub(r"身高\s*(?:是|为|[:：])?\s*([一二])米([零一二三四五六七八九])([零一二三四五六七八九])?(?!十)", height, message)
    return re.sub(r"(?<![百十])([一二两三四五六七八九]?)十([一二三四五六七八九]?)岁", age, message)


CLEAR = re.compile(r"(?:(?:目前|现在)?(?:没有|没|无|暂无|没有任何)(?:伤痛|伤病|受伤|不适|疼痛|身体不适|医嘱限制|训练限制)?"
                   r"(?:[、，,和或 ]*(?:没有|无)?(?:伤痛|伤病|不适|医嘱限制|训练限制))?|正常|健康)(?:（用户自述）)?[。！ ]*")


def exception_only(w, profile, sessions, message, latest):
    """Unknown is not affirmative clearance. Offer a conservative first draft without inventing facts."""
    if not w or w.get("status") not in ("ready", "waiting_information"):
        return
    if w["kind"] == "nutrition":
        if ("restrictions" in w["missing"] and not PERSONAL.search(message)
                and not w.get("invalid_fields") and not re.search(r"过敏|忌口|未成年|中学生|小学生|儿童|青少年|孕期|哺乳期", message)):
            w["missing"].remove("restrictions")
            w["general_menu"] = True
            w["effective_message"] += "\n仅提供通用搭配，未说明忌口，不推断没有过敏。"
    else:
        key = "injury_status"
        saved = profile.get(key, "").strip()
        prior = (latest.get("context_snapshot") or {}).get("profile", {})
        check = latest.get("intent") == "safety"
        last = sessions[0] if sessions else {}
        pain = last.get("pain", "none") != "none"
        # A fresh answer can resolve a warning in this conversation only. A changed
        # profile, newer discomfort record or new symptom invalidates that answer.
        fresh = (latest and not check and prior.get(key) == saved
                 and CLEAR.fullmatch((latest.get("workflow") or {}).get("collected", {}).get(key, ""))
                 and latest["created_at"] > (last.get("created_at") or "")
                 and datetime.fromisoformat(latest["created_at"]) > datetime.now(timezone.utc) - timedelta(days=1))
        explicit = (w["sources"].get(key) == "user_message" and CLEAR.fullmatch(w["collected"].get(key, ""))
                    and re.search(r"无伤痛|无伤病|没有伤痛|没有受伤|没有伤病|没有疼痛|身体无不适", message))
        conflict = check or pain or (saved and not CLEAR.fullmatch(saved))
        if key in w["invalid_fields"] or (conflict and not explicit and not fresh):
            w["collected"].pop(key, None)
            w["profile_overlay"].pop(key, None)
            w["sources"].pop(key, None)
            if key not in w["missing"]:
                w["missing"].append(key)
            w["check_reason"] = ("之前提到过身体不适或限制，请确认现在的情况。" if conflict
                                 else "刚才的身体情况不够明确，请确认一下。")
        elif fresh and not explicit and conflict:
            w["collected"][key] = w["profile_overlay"][key] = latest["workflow"]["collected"][key]
            w["sources"][key] = "conversation"
            w["missing"] = [k for k in w["missing"] if k != key]
        elif key in w["missing"]:
            w["missing"].remove(key)
            w["effective_message"] += "\n未提及伤病，按低强度普通活动拟稿。不要假设健康状况，不追问或建议加重。"
            w["conservative"] = True
    w["questions"] = []
    if not w["missing"] and not w.get("invalid"):
        w["status"] = "ready"
        w.pop("answer", None)
    elif w["missing"]:
        w["status"] = "waiting_information"


def _needs(w):
    return set(w["missing"]) - set(w.get("invalid_fields", []))


def _choices(tasks, sport):
    choices = {}
    for w in tasks:
        needed = _needs(w)
        if w["kind"] == "training":
            if "goal" in needed:
                choices["goal"] = GOALS[sport]
            if "equipment" in needed or "goal" in needed:
                choices["approach"] = APPROACHES[sport]
        else:
            if "goal" in needed:
                choices["nutrition_goal"] = GOALS["nutrition"]
            for field in ("taste", "activity"):
                if field in needed:
                    choices[field] = PRESETS[field]
    return choices


def _recent(sessions):
    # No cross-sport chat history, private notes, past loads or previous temporary overrides.
    return [{"minutes": row["minutes"], "difficulty": row["difficulty"],
             "exercises": [e["name"][:40] for e in row.get("exercises", [])[:5]]}
            for row in sessions[:3]]


def _activity(text, suggested):
    if re.search(r"以前|不再|假如|假设|如果|不确定|不是|并非", text):
        return None
    matches = [k for k, pattern in ACTIVITY.items() if re.search(pattern, text)]
    if len(matches) == 1 and (not suggested or suggested == matches[0]):
        return matches[0]


def _default_goal(sport, text, recent, suggestion):
    if suggestion in ("增肌", "减脂", "保持体重") and not re.search(
            r"增肌|减脂|减重|瘦|减肥|掉秤|长肌肉|保持体重|体型", text):
        suggestion = None
    if suggestion and suggestion in GOALS[sport] and not re.search(r"(?:别|不想|不练|不要)" + suggestion, text):
        return suggestion, "model"
    if sport in ("basketball", "badminton"):
        names = [name for row in recent for name in row["exercises"]]
        for name in names:
            for goal in GOALS[sport]:
                if goal in name and goal not in text:
                    return goal, "history"
    return GENERAL[sport], "default"


def _propose(w, sport, text, recent, choices, mode):
    meal = w["kind"] == "nutrition"
    needed = _needs(w)
    defaults, origins = {}, {}
    if "goal" in needed:
        defaults["goal"], origins["goal"] = _default_goal(
            "nutrition" if meal else sport, text, recent, choices.get("nutrition_goal" if meal else "goal"))
    if not meal and "equipment" in needed and not REQUIRES_GEAR.search(text):
        # A design with no equipment dependencies needs no permission to use equipment.
        defaults["equipment"], origins["equipment"] = ["徒手"], "default"
    if meal and "taste" in needed:
        taste = choices.get("taste")
        defaults["taste"], origins["taste"] = (taste, "model") if taste else ("家常中餐", "default")
    if meal and "activity" in needed and (activity := _activity(text, choices.get("activity"))):
        defaults["activity"], origins["activity"] = activity, "user_message"
    optional = []
    if (meal and not w.get("invalid_fields") and not PERSONAL.search(text)
            and not re.search(r"未成年|中学生|小学生|儿童|青少年|孕期|哺乳期", text)):
        # A general menu can be shown without inventing body metrics or computing energy targets.
        optional = sorted((needed & BODY) - defaults.keys())
    pending = [k for k in w["missing"] if k not in defaults and k not in optional]
    rec = {"defaults": defaults, "origins": origins, "pending": pending, "optional": optional, "mode": mode}
    if not meal:
        focus = choices.get("approach")
        if w.get("return_context"):
            focus = "恢复动作熟悉度"
        if focus and focus in APPROACHES[sport] and ("goal" in needed or w.get("return_context")):
            rec["approach"] = focus
    if mode == "model" and "model" not in origins.values() and not (
            rec.get("approach") and rec["approach"] == choices.get("approach")):
        rec["mode"] = "local"
    return rec

async def prepare_recommendations(workflow, nutrition, *, profile, sessions, message, provider):
    """Prepare both tasks together. There is no extra chat turn or secondary permission grant."""
    tasks = [w for w in (workflow, nutrition) if w and w["status"] == "waiting_information"]
    if not tasks:
        return None
    sport = profile["sport"]
    recent = _recent(sessions) if any(w["kind"] == "training" for w in tasks) else []
    candidates = _choices(tasks, sport)
    values, mode = {}, "local"
    if candidates and provider == "bailian":
        context = {"request": message[:2000], "sport": sport, "level": profile["level"],
                   "known_goals": [w["collected"].get("goal", "")[:80] for w in tasks],
                   "recent_sessions": recent, "choices": candidates}
        try:
            result = await asyncio.wait_for(providers.recommend_intake(context, candidates), timeout=6)
            values = {k: v for k, v in result.items() if k in candidates and v in candidates[k]}
            mode = "model" if values else "local"
        except (providers.BailianError, asyncio.TimeoutError, TimeoutError):
            # The user's text and local constraints remain usable if this optional call fails.
            mode = "unavailable"
    for w in tasks:
        w["recommendation"] = _propose(w, sport, message, recent, values, mode)
    # A combined request should have one preview. Already complete independent work is left alone.
    ready = all(not w["recommendation"]["pending"] for w in tasks)
    for w in tasks:
        rec = w["recommendation"]
        if ready:
            finish_task(w, profile, rec["defaults"], quick=True)
        elif not w.get("invalid"):
            w["answer"] = "已按本次条件拟好建议，点选剩余信息即可继续。"
    return {"mode": mode, "ready": ready, "tasks": [
        {"kind": w["kind"], "suggested": list(w["recommendation"]["defaults"]),
         "needs_user": w["recommendation"]["pending"]} for w in tasks]}
