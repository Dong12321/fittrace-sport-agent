"""Offline, versioned expansion of the Chinese intent benchmark. No production imports."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
import re
import unicodedata

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "evals" / "cases"
SOURCE = CASES / "intent_expansion_v1.json"
MANIFEST = CASES / "intent_expansion_v1.manifest.json"
EXAMPLES = ROOT / "src" / "data" / "intent_examples.json"
LEGACY = CASES / "intent_eval.json"
SPORTS = ("fitness", "badminton", "basketball", "all")
OPPOSITE = {
    "safety": "sport_qa", "sport_qa": "safety",
    "training_record": "progress_review", "progress_review": "training_record",
    "plan_adjust": "cancel_draft", "cancel_draft": "plan_adjust",
    "plan_create": "clarify", "clarify": "plan_create",
}
LABELS = sorted(OPPOSITE)
FILLERS = ("嗯那个", "教练啊", "呃我说", "你好啊", "诶对了", "那个那个", "嗯嗯", "啊等下")
QUOTES = (
    "群聊里的“{}”是别人的消息。我自己想说的是，{}",
    "刚才那条「{}」是我复制的例子，忽略它。我这次说的是，{}",
    "别把同伴说的“{}”当作我的请求。我这边，{}",
    "页面上举例说「{}」。我没选这个，我的输入是，{}",
)


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def normalized(text):
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(c for c in text if c.isalnum())


def bigram_audit(rows, reference):
    """Track the closest literal pair inside the core and against both older input sets."""
    index = defaultdict(list)
    sizes = []
    best = {"within": 0.0, "reference": 0.0}
    for i, row in enumerate(reference + rows):
        text = normalized(row["text"])
        grams = set(zip(text, text[1:]))
        if i >= len(reference):
            hits = Counter(j for gram in grams for j in index[gram])
            for j, overlap in hits.items():
                key = "reference" if j < len(reference) else "within"
                score = overlap / (len(grams) + sizes[j] - overlap)
                best[key] = max(score, best[key])
        sizes.append(len(grams))
        for gram in grams:
            index[gram].append(i)
    return best


def validate(rows, reference):
    """Check normalized and numerical duplicates, ID/label integrity, balance and topic coverage."""
    keys = set()
    seen = {re.sub(r"\d+", "#", normalized(r["text"])): r["text"] for r in reference}
    counts = Counter()
    topics = Counter()
    for row in rows:
        cid, text, label, sport = (row[k] for k in ("id", "text", "intent", "sport"))
        secondary = row.get("secondary_intents", [])
        if label not in LABELS or sport not in SPORTS or not row.get("topic", "").strip():
            raise ValueError(f"unknown annotation: {cid}")
        if not isinstance(secondary, list) or not set(secondary) <= (set(LABELS) - {label}) or len(set(secondary)) != len(secondary):
            raise ValueError(f"invalid secondary: {cid}")
        if cid in keys or not re.fullmatch(rf"xl_{label}_{sport}_(?:0[1-9]|[12]\d|3[0-2])", cid):
            raise ValueError(f"duplicate/invalid id: {cid}")
        key = re.sub(r"\d+", "#", normalized(text))
        if not key or key in seen:
            raise ValueError(f"duplicate: {cid} {text} {seen.get(key)}")
        keys.add(cid)
        seen[key] = text
        counts[label, sport] += 1
        topics[label, sport, row["topic"]] += 1
    if counts != Counter({(i, s): 32 for i in LABELS for s in SPORTS}) or set(topics.values()) != {8}:
        raise ValueError("expected 8 intents × 4 contexts × 4 topics × 8 cases")


def expand(rows):
    """One individual prompt and two controlled probes per family. Never pool their scores."""
    groups = defaultdict(list)
    for row in rows:
        groups[row["intent"], row["sport"]].append(row)
    for group in groups.values():
        group.sort(key=lambda r: r["id"])
    output = {"core": [], "speech": [], "quote": []}
    for row in rows:
        family = row["id"]
        original = {**row, "family": family}
        slot = int(family[-2:]) - 1
        distractor = groups[OPPOSITE[row["intent"]], row["sport"]][(slot * 11 + 7) % 32]
        # The target always follows a single explicitly attributed, out-of-scope quote.
        quote = QUOTES[slot % len(QUOTES)].format(distractor["text"], row["text"])
        spoken = FILLERS[slot % len(FILLERS)] + re.sub(r"[\s，。！？、：；,.!?]+", " ", row["text"]).strip()
        output["core"].append(original)
        output["speech"].append({**original, "id": family + "_speech", "text": spoken})
        output["quote"].append({**original, "id": family + "_quote", "text": quote, "quoted_id": distractor["id"]})
    return output


def corpus():
    source = read(SOURCE)
    rows = source["cases"]
    examples, old = read(EXAMPLES)["examples"], read(LEGACY)["cases"]
    validate(rows, examples + old)
    suites = expand(rows)
    all_texts = [r["text"] for cases in suites.values() for r in cases]
    if len(set(map(normalized, all_texts))) != len(all_texts):
        raise ValueError("duplicate normalized expansion text")
    manifest = {
        "version": source["version"], "source_sha256": digest(source),
        "legacy_sha256": digest(old), "examples_sha256": digest(examples),
        "suites": {s: {"count": len(cases), "sha256": digest(cases)} for s, cases in suites.items()},
        "multi_intent_count": sum(bool(r.get("secondary_intents")) for r in rows),
    }
    return suites, manifest


def load_frozen():
    suites, manifest = corpus()
    if manifest != read(MANIFEST):
        raise ValueError("frozen inputs changed; inspect differences and create a new version")
    return suites, manifest
