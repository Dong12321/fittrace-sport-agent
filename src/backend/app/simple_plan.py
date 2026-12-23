"""Bounded local alternative for unsupported equipment. No model proposal is copied."""
import re


def asks_again(result, workflow):
    """Only repeat questions about settled logistics qualify. Never override a safety refusal."""
    if result.get("plan") or not workflow or workflow.get("kind") != "training" or workflow["status"] != "ready":
        return False
    text = result.get("answer") or ""
    if re.search(r"医生|就医|医疗|危险|建议暂停|暂不适合|不宜|禁忌|症状|不能为|现实伤痛|急性", text):
        return False
    if workflow.get("conservative") and re.search(
            r"(?:请|先|需要|确认|告知|有没有|是否).{0,16}(?:伤痛|伤病|受伤|不适)|(?:伤痛|伤病|受伤|不适).{0,10}[?？吗]", text):
        return True
    return bool(re.search(
        r"(?:告诉|需要你|还需|请|先|补充|确认|提供|哪些|是否有|有没有).{0,22}(?:器材|器械|场地|搭档|训练目标|时长)"
        r"|(?:器材|器械|场地|搭档|训练目标|时长).{0,16}(?:哪些|什么|多久|吗|[?？])", text))


def no_gear_plan(profile, workflow, sessions):
    """A single short practice, never a rehabilitation prescription or automatic activation."""
    health = profile.get("injury_status", "")
    if not (workflow.get("conservative") and not health) and not re.fullmatch(r"(?:无伤痛|无伤病|没有伤痛|无不适|身体无不适|无)(?:（用户自述）)?", health):
        return None
    if sessions and sessions[0].get("pain", "none") != "none":
        return None
    if re.search(r"拒绝徒手|(?:不想|不要|不能|不做)徒手|只(?:能|许)?做|(?:只练|只用|必须).{0,6}(?:杠铃|哑铃|器械|球拍|篮球)", workflow.get("effective_message", "")):
        return None
    sport = profile["sport"]
    total = min(profile["available_minutes"], 30)
    completed = sessions[0].get("completion_percent") if sessions else None
    if sessions and (sessions[0].get("difficulty", 0) >= 8 or (completed is not None and completed < 80)):
        total = max(5, int(total * .8))
    warm = min(6, max(1, total // 3))
    end = min(4, max(1, total // 5))
    title, practice = {
        "fitness": ("小幅屈膝与推墙练习", "双脚站稳，小幅屈膝再起身。有稳固墙面时，可在舒适距离双手扶墙，缓慢屈肘再推回。没有合适墙面就改原地踏步。"),
        "badminton": ("分腿准备与回位", "在空旷平地摆好准备姿势，缓慢向一侧迈小步，再回到起点，左右交替。空间有限时原地复习重心转移。"),
        "basketball": ("准备姿势与重心转移", "双脚站稳，略屈膝，左右缓慢转移重心。空间足够时向侧方迈一步再收回，不急停或跳跃。"),
    }[sport]
    goal = "逐步恢复训练" if workflow.get("return_context") else "轻量基础练习"
    return {
        "title": f"{goal} · {total} 分钟以内", "sport": sport, "source_ids": [],
        "rationale": f"本次先用徒手动作熟悉节奏，不沿用以前的负重。{total} 分钟含休息，可以提前结束。",
        "blocks": [
            {"name": "轻松热身", "minutes": warm,
             "instructions": "检查地面和周围空间，轻松原地踏步、缓慢绕肩。如有不适就停止。"},
            {"name": title, "minutes": total - warm - end,
             "instructions": practice + "每个动作先慢做几次，充分休息，感觉轻松再继续。疼痛或不适立即停止。"},
            {"name": "放松与回顾", "minutes": end,
             "instructions": "放慢步速，恢复自然呼吸。记下实际时长和体感，下次先看恢复情况。"},
        ],
    }
