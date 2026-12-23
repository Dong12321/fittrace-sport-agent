"""Read only literal workout measurements. All values are shown before confirmation."""
import re

from .function_tools import TOPICS

_NAMES = re.compile("|".join(sorted(TOPICS["fitness"], key=len, reverse=True)))
_COUNT = r"(\d{1,5}|[一二两三四五六七八九十])"


def _number(value):
    return int(value) if value.isdigit() else "零一二三四五六七八九十".index(value.replace("两", "二"))


def _exercises(text):
    matches = list(_NAMES.finditer(text))
    for index, match in enumerate(matches):
        after = text[match.end():matches[index + 1].start() if index + 1 < len(matches) else None]
        # Never treat body measurements as exercise loads, or the other way around.
        block = re.split("体重|身高|体脂|备注", after)[0]
        reps = re.search(r"(?:每组|做了?|[x×*])?\s*" + _COUNT + r"\s*(?:个|次)", block, re.I)
        if not reps:
            continue
        weight = re.search(r"(?<![\d.])(\d{1,4}(?:\.\d+)?)\s*(?:kg|公斤|千克)", block, re.I)
        if not weight and not re.search("徒手|俯卧撑|引体向上|自重", match[0] + block):
            continue
        sets = re.search(_COUNT + r"\s*组", block)
        count = _number(sets[1]) if sets else 1
        kg, n = float(weight[1]) if weight else 0, _number(reps[1])
        if not 1 <= count <= 100 or not 1 <= n <= 1000 or kg > 1000:
            raise ValueError("请核对动作的组数、重量和次数。")
        yield {"name": match[0], "sets": [{"weight_kg": kg, "reps": n} for _ in range(count)]}


def _match_result(text, verbs):
    if before := re.search(_COUNT + r"\s*(?:局|场)?[" + verbs + "]", text):
        return _number(before[1])
    if after := re.search("[" + verbs + r"](?:了)?\s*" + _COUNT + r"\s*(?:局|场)", text):
        return _number(after[1])


def measurements(text, sport):
    fields, summary = {}, []
    if percent := re.search(r"完成(?:度|率|了)?\s*[:：]?\s*(\d{1,4})\s*[%％]", text):
        if int(percent[1]) > 100:
            raise ValueError("完成度应在 0% 到 100% 之间。")
        fields["completion_percent"] = int(percent[1])
        summary.append(f"完成度 {int(percent[1])}%")
    if sport == "fitness":
        exercises = list(_exercises(text))
        if exercises:
            if len(exercises) > 30:
                raise ValueError("一条训练记录最多可填 30 个动作。")
            fields["exercises"] = exercises
            for exercise in exercises:
                sets = exercise["sets"]
                load = f"{sets[0]['weight_kg']:g} 公斤，" if sets[0]["weight_kg"] else ""
                summary.append(f"{exercise['name']} {load}{len(sets)} 组，每组 {sets[0]['reps']} 次")
    elif sport in {"basketball", "badminton"}:
        wins, losses = _match_result(text, "赢胜"), _match_result(text, "输负")
        if wins is not None and losses is not None:
            total = re.search(r"打了\s*" + _COUNT + r"局", text)
            if max(wins, losses) > 1000 or (total and wins + losses != _number(total[1])):
                raise ValueError("胜负场数与总局数不符，请核对。")
            fields.update(session_type="match", wins=wins, losses=losses)
            summary.append(f"{wins} 胜 {losses} 负")
        if sport == "basketball":
            shots = re.search(r"(?:投篮?|出手)(?:了)?\s*(\d{1,5})\s*(?:次|个|球)?[，, ]*(?:命中|进|中)(?:了)?\s*(\d{1,5})", text)
            shots = shots or re.search(r"(\d{1,5})\s*投\s*(\d{1,5})\s*中", text)
            if shots:
                attempts, made = int(shots[1]), int(shots[2])
                if made > attempts:
                    raise ValueError("命中数不能大于出手数，请核对后重新报数。")
                fields.update(shots_attempted=attempts, shots_made=made)
                summary.append(f"投篮 {attempts} 次，命中 {made} 次")
    return fields, "、".join(summary)


def metric_summary(text, sessions):
    """Use only comparable rows. One observation is insufficient to claim improvement."""
    if re.search("胜率|胜负|赢了几|赢了多少", text):
        rows = [(s["wins"], s["wins"] + s["losses"]) for s in sessions if s.get("wins") is not None]
        name = "胜率"
    elif re.search("命中率|投篮数据|投篮表现|投中了几", text):
        rows = [(s["shots_made"], s["shots_attempted"]) for s in sessions if s.get("shots_attempted")]
        name = "投篮命中率"
    else:
        return None
    rows = [(hits, total) for hits, total in rows if total]
    if not rows:
        return "empty", f"没有可用于计算{name}的记录。"
    total = sum(n for _, n in rows)
    hits = sum(n for n, _ in rows)
    result = f"查到 {len(rows)} 条记录，{name} {100 * hits / total:.1f}%（{hits}/{total}）。".replace(".0%", "%")
    if len(rows) == 1:
        return "ok", result + "只有一次记录，暂时无法判断变化。"
    recent, previous = [100 * k / n for k, n in rows[:2]]
    return "ok", result + f"上一次为 {previous:.1f}%，最近一次为 {recent:.1f}%。"
