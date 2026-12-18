"""Human-readable references for user responses; stored audit traces stay intact."""
import re

CHUNK_ID = re.compile(r"(?<![\w-])(?:BA|BB|FT)-\d{3}(?:::\d{2})?(?![\w:])")
BRACKET = re.compile(r"[\[【［]([^\]】］\n]{0,500})[\]】］]")
BARE_ID = re.compile(r"(?:片段\s*(?:ID|编号)\s*[:：]?\s*)?(?<![\w-])(?:BA|BB|FT)-\d{3}(?:::\d{2})?(?![\w:])", re.I)


def user_evidence(evidence):
    return [dict(item, parent_title=item.get("parent_title") or item.get("title", "参考资料").split(" / ", 1)[0]) for item in evidence or []]


def readable_references(text, evidence):
    if not isinstance(text, str):
        return text
    titles = {}
    cited = set()
    for item in user_evidence(evidence):
        titles[item["id"]] = item["parent_title"]
        titles[item.get("parent_id") or item["id"].split("::", 1)[0]] = item["parent_title"]

    def names(ids):
        return list(dict.fromkeys(titles.get(i) or titles.get(i.split("::", 1)[0]) for i in ids if titles.get(i) or titles.get(i.split("::", 1)[0])))

    def bracket(match):
        ids = CHUNK_ID.findall(match[1])
        if not ids:
            return match[0]
        documents = [name for name in names(ids) if name not in cited]
        cited.update(documents)
        return "（参考" + "、".join(f"《{title}》" for title in documents) + "）" if documents else ""

    result = BRACKET.sub(bracket, text)
    def bare(match):
        documents = [name for name in names(CHUNK_ID.findall(match[0])) if name not in cited]
        cited.update(documents)
        return "《" + documents[0] + "》" if documents else ""
    result = BARE_ID.sub(bare, result)
    return re.sub(r"参考\s*（参考", "（参考", result)


def user_plan(plan, evidence=()):
    if not plan:
        return plan
    return {**plan, "title": readable_references(plan["title"], evidence), "rationale": readable_references(plan["rationale"], evidence), "blocks": [{**b, "instructions": readable_references(b["instructions"], evidence)} for b in plan["blocks"]]}
