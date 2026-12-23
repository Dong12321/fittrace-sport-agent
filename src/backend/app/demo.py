from .simple_plan import no_gear_plan


def generate_demo(payload):
    """Deterministic fixture mode, not a live model or validated coaching advice."""
    profile = payload["profile"]
    sessions = payload["sessions"]
    intent = payload["intent"]
    if intent == "clarify":
        return {"answer": "请先告诉我你想安排训练、调整计划，还是了解某个技术问题。可用时间、场地和搭档也可以一起告诉我。", "plan": None}
    if intent == "training_record":
        return {"answer": "还没有保存记录。需要打卡时可以直接回复“帮我记下”，再补充实际时长和主观难度。", "plan": None}
    if intent == "progress_review":
        if not sessions:
            answer = "还没有你提交的训练记录，暂时无法评价进展。先完成一次训练并记录实际时长和感受，再一起复盘。"
        else:
            total = sum(s["minutes"] for s in sessions)
            answer = f"已有 {len(sessions)} 次实际记录，总计 {total} 分钟；最近一次主观难度为 {sessions[0]['difficulty']}/10。这些能说明执行情况，尚不足以证明专项技术提升。最近反馈：{sessions[0]['notes'] or '未填写'}"
        return {"answer": answer, "plan": None}
    if intent == "safety":
        return {"answer": "你提到了身体异常，本次不自动安排训练或判断伤情。请先暂停当前训练安排，并向合适的专业人员确认。这里不能提供诊断或康复处方。", "plan": None}
    if intent == "cancel_draft":
        return {"answer": "好的，不保存或确认任何草稿。当前已生效计划保持原样。", "plan": None}
    if intent not in ("plan_create", "plan_adjust"):
        evidence = payload["evidence"]
        if not evidence:
            return {"answer": "探索资料中暂时没有足够相关的内容。可以补充具体动作或问题；演示模式不会编造来源。", "plan": None}
        first = evidence[0]
        return {"answer": f"演示资料摘录：{first['text']}\n\n来源：{first['title']} [{first['id']}]。这些是尚未专业核实的探索资料，不是效果保证。切换百炼可获得基于这些资料组织的回答。", "plan": None}
    minutes = profile["available_minutes"]
    rationale = "按照本次可用时间、场地和搭档条件组织；内容为探索演示，尚未进行专项专业审核。"
    if (sessions and sessions[0].get("pain","none") != "none" and not (
            (payload.get("workflow") or {}).get("sources", {}).get("injury_status") in {"user_message", "conversation"}
            and "无伤痛" in profile.get("injury_status", "") and (payload.get("workflow") or {}).get("reviewed_discomfort"))):
        return {"answer":"最近一次记录包含身体不适，暂不自动安排或增加负荷。请先确认当前身体情况，再讨论可执行内容。","plan":None}
    if sessions and (sessions[0]["difficulty"] >= 8 or (sessions[0].get("completion_percent") is not None and sessions[0]["completion_percent"] < 80)):
        minutes = max(5, round(minutes * 0.8))
        rationale += f" 最近一次记录的主观难度为 {sessions[0]['difficulty']}/10，完成度为 {sessions[0].get('completion_percent', '未填写')}；本次演示缩短总时间，等待你确认。"
    warm = max(1, min(5, minutes // 5))
    finish = max(1, min(5, minutes // 5))
    main = minutes - warm - finish
    sport_name = {"fitness":"健身","badminton":"羽毛球","basketball":"篮球"}[profile["sport"]]
    use_court = profile["sport"] != "fitness" and profile["has_court"]
    if profile["sport"] == "fitness":
        name = "单人徒手动作练习"
        instructions = ("选一个已经掌握、符合本次目标的徒手动作。先慢做一遍，再按熟悉的节奏分组练习。"
                        "休息也算在本段时间内，到点结束。出现不适立即停止。")
        exercises = (payload.get("workflow") or {}).get("repeat_exercises")
        if (payload.get("workflow") or {}).get("return_context"):
            if not exercises and (plan := no_gear_plan(profile, payload["workflow"], sessions)):
                return {"answer": "复训草稿已拟好，确认后生效。", "plan": plan}
            name = "逐步恢复 · 动作熟悉"
            rationale = f"本次目标是{profile['goal']}。按现有器材重新熟悉动作，不沿用停练前的负重。"
        if exercises:
            name = "复习" + exercises[0] + ("等动作" if len(exercises) > 1 else "")
            instructions = ("上次记录的动作有" + "、".join(exercises) + "。在本段时间内按原顺序复习，"
                            "休息也计入时长。无需追赶上次的组数和重量，出现不适立即停止。")
    elif use_court:
        name = "场上基本技术练习"
        instructions = "选一个已经学会的基础动作，按熟悉节奏练习，记录完成情况；不要自行增加强度。"
    else:
        name = "无场地技术回顾"
        instructions = "在安全空间观看或回顾一个熟悉的基础动作，口述关键步骤；不要求挥拍、投篮或搭档。"
    return {
        "answer": f"{minutes} 分钟的{sport_name}计划草稿已生成，尚未生效。",
        "plan": {"title": f"{sport_name} · {minutes} 分钟训练安排", "rationale": rationale, "sport": profile["sport"], "blocks": [
            {"name": "准备与状态检查", "minutes": warm, "instructions": "检查环境、器材和当前状态；存在不适时不要开始训练。", "requires_partner": False, "requires_court": False},
            {"name": name, "minutes": main, "instructions": instructions, "requires_partner": False, "requires_court": use_court},
            {"name": "结束与记录", "minutes": finish, "instructions": "结束练习，记录实际完成时长、主观难度与下次需要调整的地方。", "requires_partner": False, "requires_court": False}
        ], "source_ids": []}
    }
