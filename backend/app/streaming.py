"""Request-local chat events. Only curated labels and visible answer text leave the server."""
import asyncio
from contextvars import ContextVar
import json
import re
import time

import anyio
from pydantic_core import from_json

from .presentation import readable_references


current = ContextVar("chat_stream", default=None)
STAGES = {"intent": "正在理解你的问题", "context": "正在查看档案和训练记录",
          "retrieve": "正在查找相关资料", "generate": "正在整理回答",
          "validate": "正在核对回答", "intake_reply": "正在核对计划条件",
          "pause_for_tool": "正在准备记录确认单"}
TOOLS = {"info": "正在整理训练条件", "constraints": "正在检查训练限制",
         "trend": "正在统计训练趋势", "video": "正在查找教学视频",
         "meal": "正在整理饮食搭配", "plan": "正在准备训练计划"}
# Do not show a partial citation or a record identifier before the final formatter.
UNFINISHED = re.compile(r"[\[【［][^\]】］\n]*$|(?:片(?:段(?:\s*(?:I[D]?|编号)?\s*[:：]?\s*)?)?)?(?:[BF](?:A|B|T)?(?:-\d{0,3}(?::(?::\d{0,2})?)?)?)$|片(?:段(?:\s*(?:I[D]?|编号)?\s*[:：]?\s*)?)?$", re.I)


class ChatStream:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.start = time.perf_counter()
        self.first = self.last = None
        self.text = ""
        self.steps = []
        self.intent = "unknown"
        self.model = None
        self.teaching_guard = None

    def progress(self, label):
        if label:
            self.queue.put_nowait(("progress", {"label": label}))

    def preview(self, raw, evidence):
        try:
            doc = from_json(raw, allow_partial="trailing-strings")
        except ValueError:
            return
        answer = doc.get("answer") if isinstance(doc, dict) else None
        if not isinstance(answer, str) or len(answer) > 12000:
            return
        if self.teaching_guard and (len(answer) > 500 or self.teaching_guard.search(answer)):
            return
        text = readable_references(UNFINISHED.sub("", answer), evidence)
        if not text.startswith(self.text) or len(text) == len(self.text):
            return
        self.last = time.perf_counter()
        if self.first is None:
            self.first = self.last
        self.queue.put_nowait(("delta", {"text": text[len(self.text):]}))
        self.text = text

    def metrics(self, status):
        elapsed = (self.last - self.first) if self.first else 0
        return {"ttft_ms": round((self.first - self.start)*1000) if self.first else None,
                "chars_per_second": round(len(self.text)/elapsed, 1) if elapsed else None,
                "duration_ms": round((time.perf_counter()-self.start)*1000),
                "interruptions": int(status in ("failed", "cancelled")), "status": status}


def frame(event, data):
    # ASCII framing also works in mini-program runtimes without TextDecoder.
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=True, separators=(',', ':'))}\n\n"


async def events(produce):
    stream = ChatStream()

    async def worker():
        token = current.set(stream)
        try:
            await produce(stream.queue)
        finally:
            current.reset(token)
            stream.queue.put_nowait(None)

    task = asyncio.create_task(worker())
    try:
        yield ": connected\n\n"
        while True:
            try:
                item = await asyncio.wait_for(stream.queue.get(), 10)
            except asyncio.TimeoutError:
                yield ": ping\n\n"
                continue
            if item is None:
                break
            yield frame(*item)
    finally:
        task.cancel()
        with anyio.CancelScope(shield=True):
            await asyncio.gather(task, return_exceptions=True)
