from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import math
import re
from dataclasses import dataclass, field
from uuid import uuid4

import numpy as np
from project_paths import DATA, runtime_dir
from .understanding import (asks_for_plan, asks_for_revision, declines_plan, finished_focus,
                           only_learning, training_focus, understand_request)


EXAMPLES_PATH = DATA / "intent_examples.json"
INTENTS = {
    "safety", "cancel_draft", "progress_review", "training_record",
    "plan_adjust", "plan_create", "clarify", "sport_qa",
}
SEMANTIC_THRESHOLD = 0.78
SEMANTIC_MARGIN = 0.05
MODEL_THRESHOLD = 0.62
_dense_cache = None
_dense_lock = None
_dense_lock_loop = None


READ_CAPABILITIES = ("profile", "equipment", "history", "current_plan", "meal", "trend")


@dataclass(frozen=True)
class IntentResult:
    primary_intent: str
    secondary_intents: list[str] = field(default_factory=list)
    confidence: float = 0.0
    method: str = "fallback"
    matched_id: str | None = None
    stages: list[dict] = field(default_factory=list)
    capabilities: list[str] = field(default_factory=list)

    def trace_metadata(self):
        return {"intent": self.primary_intent, "secondary_intents": self.secondary_intents, "confidence": self.confidence, "method": self.method, "matched_id": self.matched_id, "stages": self.stages}


def _result(primary, confidence, method, secondary=None, matched_id=None, stages=None, capabilities=None):
    if primary not in INTENTS:
        raise ValueError("unknown intent")
    if not math.isfinite(float(confidence)) or not 0 <= float(confidence) <= 1:
        raise ValueError("invalid intent score")
    secondary = [item for item in dict.fromkeys(secondary or []) if item in INTENTS and item != primary]
    if capabilities is not None and (not isinstance(capabilities, list)
                                     or any(tag not in READ_CAPABILITIES for tag in capabilities)):
        raise ValueError("unknown read capability")
    return IntentResult(primary, secondary, round(float(confidence), 4), method, matched_id, stages or [],
                        list(dict.fromkeys(capabilities or [])))


def _normalized(text):
    return re.sub(r"[\s，。！？!?、,.；;：:“”\"'（）()]+", "", str(text).lower())


def requests_training_write(text):
    """A semantic or model label alone cannot offer a write action."""
    verb = r"(?:记录|记一下|记下|打个?卡|登记|存下来)"
    if re.search(r"(?:别|不要|不用|不必|无需|不想|不|取消|怎么|如何|怎样)\s*(?:帮我)?\s*(?:保存|" + verb + ")", text):
        return False
    return bool(re.search(r"(?:^|帮我|给我|请|顺便)" + verb, text)
                or re.search(r"[，。；,;！!]\s*(?:打个?卡|登记|记一下|记下|存下来|记录(?:这次|今天|刚才))", text)
                or re.search(r"把[^，。；,;！!]{0,28}(?:训练|练习|比赛|打球|分钟)[^，。；,;！!]{0,12}存下来", text))


def reported_effort(text):
    """A duration followed by an actual effort rating is feedback, never permission to log."""
    return bool(re.search(
        r"(?:^|刚刚|刚才|今天|本次|这次|昨天|已经)(?:训练|练习|运动|练)了?\s*"
        r"(?:[一二两三四五六七八九十百\d]+\s*分钟|半小时)[，,。；; ]*(?:主观难度|难度|体感|RPE)"
        r"\s*(?:是|为|[:：])?\s*[一二三四五六七八九十\d]", text, re.I))


def _draft_response(text):
    """Handle explicit decisions on a draft before words like 安排 start a new one."""
    item = r"(?:训练计划|计划|安排|课表|草稿|方案|[这那]一?版|[本这上]次的?(?:修改|调整))"
    reference = r"(?:(?:刚才|刚刚|之前|上次|本次|这次|当前|最新|未确认)的?)?(?:[这那上]一?[个份套版]的?)?"
    if re.search(rf"(?:怎么|如何|怎样|能否|是否可以).{{0,6}}(?:取消|撤回|撤掉).{{0,12}}{item}", text):
        return "sport_qa"
    # Rejecting part of a plan is an edit. A negated cancellation is not a rejection.
    if re.search(r"(?:不要|别|无需|不用)(?:取消|撤回|撤掉)|取消[^，。；,;]{0,20}(?:部分|项目)", text):
        return None
    if (re.search(r"先别|取消(?:这份|刚才的|这个|本次)?(?:训练|计划)?草稿|取消(?:这份|这次的?|刚才的|这个|本次)(?:训练)?计划|不保存|不改了|撤回", text)
            or re.search(rf"(?:(?:别|不要|不想|不)(?:采用|使用|用|确认)|撤掉){reference}{item}", text)
            or re.search(rf"{item}(?:我|就|先|暂时|都){{0,2}}(?:不要了|不用了|当我没说|搁置|撤掉|不采用)", text)
            or re.fullmatch(r"请?(?:帮我)?取消(?:(?:本次|这个|这次|当前)?(?:训练计划|计划|安排|制定))?[吧了。！!\s]*", text)):
        return "cancel_draft"
    return None


def classify_by_rules(message):
    """Return only high-precision decisions; coverage belongs to later layers."""
    text = message.strip()
    symptom_terms = r"伤痛|伤病|受伤|疼痛|不适|肿胀|头晕|拉伤|扭伤|崴脚|胸闷|眼前发黑"
    symptoms = re.sub(rf"(?:没有|没|并无|无|未)(?:{symptom_terms})|不(?:疼|痛)", "", text)
    symptoms = re.sub(r"(?:没有|并无|无)(?:肩膀?|手腕|脚踝|膝盖?|腰|颈|头|背)(?:酸)?(?:痛|疼)", "", symptoms)
    symptoms = re.sub(r"(?:如何|怎么|怎样)(?:才能|可以)?(?:降低|减少)[^，。；,;！？!?]{0,10}?(?:受伤|扭伤|拉伤)风险", "", symptoms)
    symptoms = re.sub(rf"(?:如何|怎么|怎样|想(?:知道)?(?:如何|怎么|怎样)?|为了)(?:才能|可以)?(?:避免|预防|防止)[^，。；,;！？!?]{{0,8}}?(?:{symptom_terms})", "", symptoms)
    symptoms = re.sub(r"(?:没(?:有)?|并无|无)(?:生病|发热|发烧|感冒|医嘱限制|身体不适)", "", symptoms)
    if re.search(r"疼|痛|肿|受伤|头晕|胸闷|喘不上气|眼前发黑|不能承重|没法承重|刺痛|麻木|崴(?:了|脚)|扭伤|拉伤|"
                 r"术后|伤后康复|医(?:生|嘱).{0,8}(?:禁止|不让|避免|不能|暂停)|"
                 r"(?<!无)(?<!没)(?<!没有)(?:正在生病|生病了|身体不舒服|(?:今天|有点|我|现在|感觉)不舒服|(?:我|今天|目前|现在)(?:还在|有点)?(?:生病|感冒|发热)|发烧|发热了|感冒了|身体不适|有伤病|伤还没好|有医嘱限制)", symptoms):
        adjustment = asks_for_revision(text) or re.search(r"(?:下次|训练|计划).{0,8}(?:调轻|调低|降低强度)", text)
        return _result("safety", 0.99, "rules-v2", ["plan_adjust"] if adjustment else [], "rule:safety")
    if only_learning(text) and declines_plan(text) and not re.search(r"取消|撤回|撤掉|不采用|不确认", text):
        return _result("sport_qa", 0.97, "rules-v2", matched_id="rule:no_plan")
    if draft_response := _draft_response(text):
        return _result(draft_response, 0.98, "rules-v2",
                       matched_id="rule:cancel_draft" if draft_response == "cancel_draft" else "rule:cancel_help")

    asks_logging = bool(re.search(r"(?:怎么|如何|怎样|是否|能否).{0,12}(?:记录|打卡)|(?:记录|打卡)(?:里|中|的字段|需要|应该|有哪些)", text))
    if re.search(r"(?:什么叫|什么是|如何理解|怎么做).{0,6}(?:训练复盘|训练记录|复盘)|(?:复盘|训练记录)是什么", text):
        return _result("sport_qa", 0.97, "rules-v2", matched_id="rule:review_help")
    reports_session = bool(re.search(r"(?:练了|训练了)\s*\d+|(?:记录|打卡)(?:一下)?(?:我|今天|昨天|本次|这次|刚才)|(?:刚|已经)(?:练完|打完)", text))
    reports_session |= bool(re.search(r"(?:刚才|今天|刚刚|刚|昨天).{0,6}打了[一二两三四五六七八九十\d]+局|(?:练习|训练|比赛)结束了", text))
    requests_record = requests_training_write(text)
    recording = reports_session or reported_effort(text) or finished_focus(text) or (requests_record and not asks_logging)
    personal_metric = re.search(r"(?:我|这几次|最近|上次|这周|本周|过去).{0,15}(?:胜率|命中率|投篮数据|胜负)", text)
    if not recording and only_learning(text) and not personal_metric:
        return _result("sport_qa", 0.97, "rules-v2", matched_id="rule:planning_help")
    adjusting = asks_for_revision(text) or bool(re.search(r"只有|只剩|剩下|没搭档|没有搭档|没场地|没有场地", text))
    creating = asks_for_plan(text) or bool(re.search(r"安排|制定.{0,6}计划|怎么练|如何练|训练一|练习一|开始训练|训练建议|设计一节课|我练些什么", text)
                    or re.search(r"(?:想|希望|请|帮我|给我)(?:制定|制订|排|出|做|拟|列)[^，。；,;！？!?]{0,16}(?:计划|课表|排课|一节课|健身|训练)|(?:给我|帮我)排课", text))
    frame = understand_request(text)
    if frame['topic'] and frame['task'] in {'knowledge', 'clarify'}:
        creating = False
        if not recording:
            adjusting = False
    reviewing = bool(re.search(r"进步|进展|复盘|回顾|总结|练了多少|表现如何|有没有提升|比较.{0,8}训练|最近.{0,8}(?:涨|提升)", text))
    reviewing |= bool(personal_metric or re.search(r"(?:我|历史|最近|这几次|这周|看看|昨天|上回|上次).{0,20}(?:改善|坚持情况|训练记录|练得怎么样|表现咋样)", text))
    refuses_plan = declines_plan(text)
    if refuses_plan:
        creating = adjusting = False
    if reviewing and not (requests_record or creating or adjusting):
        return _result("progress_review", 0.96, "rules-v2", matched_id="rule:progress_review")

    if recording and (adjusting or creating):
        primary = "plan_adjust" if adjusting else "plan_create"
        return _result(primary, 0.98, "rules-v2", ["training_record"], f"rule:{primary}+training_record")
    if recording:
        return _result("training_record", 0.98, "rules-v2", matched_id="rule:training_record")
    if reviewing and not creating and not adjusting:
        return _result("progress_review", 0.96, "rules-v2", matched_id="rule:progress_review")
    if asks_logging:
        return _result("sport_qa", 0.97, "rules-v2", matched_id="rule:logging_help")
    if refuses_plan:
        return _result("sport_qa", 0.97, "rules-v2", matched_id="rule:no_plan")
    if training_focus(text) and not asks_for_revision(text):
        return _result("plan_create", 0.93, "rules-v2", matched_id="rule:training_focus")
    if adjusting:
        return _result("plan_adjust", 0.96, "rules-v2", ["progress_review"] if reviewing else [], "rule:plan_adjust")
    if creating:
        return _result("plan_create", 0.96, "rules-v2", ["progress_review"] if reviewing else [], "rule:plan_create")
    if frame['topic'] and frame['task'] in {'knowledge', 'clarify'}:
        return _result('sport_qa' if frame['task'] == 'knowledge' else 'clarify', 0.9,
                       'request-understanding-v1', matched_id='request:skill-' + frame['task'])
    if len(text) < 4 or text in {"你好", "开始", "帮帮我", "在吗", "哈喽"} or re.fullmatch(r"(?:我该)?怎么办[呢呀啊]?[？?！!。]*", text):
        return _result("clarify", 0.97, "rules-v2", matched_id="rule:too_short")
    return None


def _load_examples():
    try:
        data = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    values = data.get("examples", data) if isinstance(data, dict) else data
    if not isinstance(values, list):
        return []
    examples = []
    for item in values:
        if not isinstance(item, dict) or item.get("intent") not in INTENTS or not str(item.get("text", "")).strip():
            continue
        examples.append({
            "id": str(item.get("id", f"example-{len(examples) + 1}")),
            "text": str(item["text"]).strip(),
            "intent": item["intent"],
            "secondary_intents": [value for value in item.get("secondary_intents", []) if value in INTENTS and value != item["intent"]],
        })
    return examples


def _examples_hash(examples):
    payload = json.dumps(examples, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _cache_path():
    return runtime_dir() / "intent-embeddings-v1.json"


def _read_dense_cache(examples):
    expected_hash = _examples_hash(examples)
    try:
        value = json.loads(_cache_path().read_text(encoding="utf-8"))
        vectors = np.asarray(value["vectors"], dtype=float)
        if value["examples_hash"] != expected_hash or value["ids"] != [item["id"] for item in examples] or vectors.ndim != 2 or vectors.shape[0] != len(examples):
            return None
        return {"examples_hash": expected_hash, "model": value["model"], "dimensions": vectors.shape[1], "vectors": vectors}
    except (OSError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return None


def _write_dense_cache(examples, embedded):
    path = _cache_path()
    temp = path.with_name(f"{path.name}.{uuid4().hex}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp.write_text(json.dumps({
            "examples_hash": _examples_hash(examples),
            "model": embedded["model"],
            "dimensions": embedded["dimensions"],
            "ids": [item["id"] for item in examples],
            "vectors": embedded["vectors"],
        }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        temp.replace(path)
    except OSError:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


async def _call(function, message, profile):
    parameters = inspect.signature(function).parameters
    value = function(message, profile.get("sport") if profile else None) if len(parameters) >= 2 else function(message)
    return await value if inspect.isawaitable(value) else value


async def _semantic_decision(message, examples, embedder):
    global _dense_cache, _dense_lock, _dense_lock_loop
    normalized = _normalized(message)
    for item in examples:
        if normalized == _normalized(item["text"]):
            return _result(item["intent"], 1.0, "semantic-exact-v1", item["secondary_intents"], item["id"]), {"layer": "semantic", "status": "matched", "mode": "exact", "matched_id": item["id"], "confidence": 1.0}
    if not embedder or not examples:
        return None, {"layer": "semantic", "status": "skipped", "reason": "embedding_unavailable" if not embedder else "no_examples"}
    query = await _call(embedder, [message], {})
    query_vector = np.asarray(query["vectors"][0], dtype=float)
    if query_vector.ndim != 1 or not np.isfinite(query_vector).all() or not np.linalg.norm(query_vector):
        raise ValueError("invalid embedding vector")

    examples_hash = _examples_hash(examples)

    def compatible_cache():
        def matches(candidate):
            return candidate and (candidate["examples_hash"], candidate["model"], candidate["dimensions"]) == (examples_hash, query["model"], query_vector.size)

        if matches(_dense_cache):
            return _dense_cache
        candidate = _read_dense_cache(examples)
        if matches(candidate):
            return candidate
        return None

    cache = compatible_cache()
    if cache is None:
        loop = asyncio.get_running_loop()
        if _dense_lock is None or _dense_lock_loop is not loop:
            _dense_lock, _dense_lock_loop = asyncio.Lock(), loop
        async with _dense_lock:
            cache = compatible_cache()
            if cache is None:
                embedded = await _call(embedder, [item["text"] for item in examples], {})
                cache = {"examples_hash": _examples_hash(examples), "model": embedded["model"], "dimensions": embedded["dimensions"], "vectors": np.asarray(embedded["vectors"], dtype=float)}
                if cache["model"] != query["model"] or cache["vectors"].shape != (len(examples), query_vector.size) or not np.isfinite(cache["vectors"]).all():
                    raise ValueError("incompatible example embeddings")
                _write_dense_cache(examples, embedded)
                _dense_cache = cache
    vectors = cache["vectors"]
    if vectors.shape != (len(examples), query_vector.size) or not np.isfinite(vectors).all():
        raise ValueError("embedding dimensions changed")
    norms = np.linalg.norm(vectors, axis=1) * max(float(np.linalg.norm(query_vector)), 1e-12)
    similarities = np.divide(vectors @ query_vector, norms, out=np.zeros(len(vectors)), where=norms > 0)
    per_intent = {}
    for index, score in enumerate(similarities):
        intent = examples[index]["intent"]
        if intent not in per_intent or score > per_intent[intent][0]:
            per_intent[intent] = (float(score), index)
    ranked = sorted(per_intent.items(), key=lambda item: item[1][0], reverse=True)
    best_intent, (best_score, best_index) = ranked[0]
    second_score = ranked[1][1][0] if len(ranked) > 1 else 0.0
    stage = {"layer": "semantic", "status": "matched" if best_score >= SEMANTIC_THRESHOLD and best_score - second_score >= SEMANTIC_MARGIN else "abstained", "mode": "dense", "model": query.get("model", cache["model"]), "matched_id": examples[best_index]["id"], "confidence": round(best_score, 4), "margin": round(best_score - second_score, 4)}
    _dense_cache = cache
    if stage["status"] == "matched":
        item = examples[best_index]
        return _result(best_intent, best_score, "semantic-dense-v1", item["secondary_intents"], item["id"]), stage
    return None, stage


def _validated_model_result(value):
    if isinstance(value, IntentResult):
        return value
    if not isinstance(value, dict):
        raise ValueError("invalid model intent result")
    return _result(value["primary_intent"], value["confidence"], "model-fallback-v1",
                   value.get("secondary_intents", []), f"model:{value.get('model', 'unknown')}",
                   capabilities=value.get("capabilities"))


async def classify_intent(message, profile=None, model_classifier=None, embedder=None, allow_remote=True):
    stages = []
    rule = classify_by_rules(message)
    if rule:
        return _result(rule.primary_intent, rule.confidence, rule.method, rule.secondary_intents, rule.matched_id, [{"layer": "rules", "status": "matched", "matched_id": rule.matched_id, "confidence": rule.confidence}])
    stages.append({"layer": "rules", "status": "abstained"})
    examples = _load_examples()
    if allow_remote and embedder is None:
        from .providers import embed_intent_texts
        embedder = embed_intent_texts
    try:
        semantic, semantic_stage = await _semantic_decision(message, examples, embedder)
    except Exception as error:
        semantic, semantic_stage = None, {"layer": "semantic", "status": "unavailable", "error_type": type(error).__name__}
    stages.append(semantic_stage)
    if semantic:
        return _result(semantic.primary_intent, semantic.confidence, semantic.method, semantic.secondary_intents, semantic.matched_id, stages)
    if allow_remote and model_classifier is None:
        from .providers import classify_bailian_intent
        model_classifier = classify_bailian_intent
    if model_classifier:
        try:
            model = _validated_model_result(await _call(model_classifier, message, profile or {}))
            accepted = model.confidence >= MODEL_THRESHOLD or model.primary_intent == "safety"
            stages.append({"layer": "model", "status": "matched" if accepted else "abstained", "model": model.matched_id, "confidence": model.confidence})
            if accepted:
                return _result(model.primary_intent, model.confidence, model.method, model.secondary_intents,
                               model.matched_id, stages, model.capabilities)
        except Exception as error:
            stages.append({"layer": "model", "status": "unavailable", "error_type": type(error).__name__})
    else:
        stages.append({"layer": "model", "status": "skipped", "reason": "remote_disabled"})
    fallback = "sport_qa" if re.search(r"什么|怎么|如何|为什么|讲解|区别|技巧|动作|器械|球拍|球线|热量|蛋白", message) else "clarify"
    stages.append({"layer": "fallback", "status": "matched", "intent": fallback})
    return _result(fallback, 0.35, "safe-fallback-v1", stages=stages)

