"""Structured diagnostic steps stored with the existing run record."""
import re
import time
from datetime import datetime, timezone
from uuid import uuid4

_SECRET = re.compile(r"\b(?:sk-[a-z\d_-]{12,}|Bearer\s+[\w.=-]{12,})", re.I)


def redact(value):
    if isinstance(value, str):
        return _SECRET.sub("[已隐藏]", value)
    if isinstance(value, dict):
        return {
            key: ("[已隐藏]" if key.lower() in {"authorization", "api_key", "password", "token", "cookie"}
                  else redact(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def trace(node, start, summary, *, status="ok", parent_span_id=None, **details):
    duration = (time.perf_counter() - start) * 1000 if start is not None else None
    return complete_span({"node": node, "status": status, "duration_ms": duration,
                          "summary": summary, **details}, parent_span_id=parent_span_id)


def complete_span(step, *, parent_span_id=None, end_ms=None):
    end_ms = time.time() * 1000 if end_ms is None else end_ms
    duration = step.get("duration_ms")
    return redact({
        "span_id": uuid4().hex,
        "parent_span_id": parent_span_id,
        "start_ms": round(end_ms - (duration or 0), 2),
        "end_ms": round(end_ms, 2),
        **step,
        "duration_ms": round(duration, 2) if duration is not None else None,
    })


def attempt_spans(attempts, parent_span_id, node="model_attempt"):
    steps = []
    end_ms = time.time() * 1000
    for attempt in reversed(attempts):
        steps.append(complete_span({
            "node": node, "status": "ok" if attempt.get("status") == "ok" else "warning",
            "duration_ms": attempt.get("duration_ms"), "summary": attempt.get("model", ""),
            "output": attempt,
        }, parent_span_id=parent_span_id, end_ms=attempt.get("end_ms", end_ms)))
        end_ms -= attempt.get("duration_ms") or 0
    return list(reversed(steps))


def stamp():
    return datetime.now(timezone.utc).isoformat()
