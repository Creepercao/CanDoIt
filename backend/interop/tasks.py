"""Short-lived read-only tasks for one authenticated peer and one API process."""
import asyncio
import time
from dataclasses import dataclass
from uuid import uuid4


class RpcError(Exception):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _lookup(text):
    from backend.api.customer_service import get_store
    from backend.customer_service import answer_message

    # No buyer identity, session history, order data or write access.
    reply = answer_message(None, text, "cream", "web", rules=get_store().rules())
    if reply["kind"] != "policy":
        return "这里只提供商品规格、活动赠品与退换规则查询。订单及人工服务请通过店铺客服办理。"
    citation = reply["citation"]
    return f'{reply["text"]}\n依据：{citation["title"]}（{citation["effective_date"]}）'


async def answer(text):
    return await asyncio.to_thread(_lookup, text)


def artifacts(text):
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Empty result")
    return [{"artifactId": uuid4().hex, "name": "answer", "parts": [{"text": text}]}]


@dataclass
class Entry:
    message_id: str
    request: tuple
    task: dict
    job: asyncio.Task | None = None
    expires: float = float("inf")


class TaskStore:
    def __init__(self, handler=answer, *, timeout=15, retention=900, limit=256):
        self.handler = handler
        self.timeout = timeout
        self.retention = retention
        self.limit = limit
        self.entries = {}
        self.messages = {}

    def _prune(self):
        now = time.monotonic()
        for key, entry in list(self.entries.items()):
            if entry.expires <= now:
                del self.messages[entry.message_id]
                del self.entries[key]

    def submit(self, message_id, text, context_id=""):
        self._prune()
        previous = self.messages.get(message_id)
        if previous:
            if previous.request != (text, context_id):
                raise RpcError(-32602, "messageId already used")
            return previous
        if len(self.entries) >= self.limit:
            raise RpcError(-32000, "Task capacity reached")
        task_id = uuid4().hex
        task = {"id": task_id, "contextId": context_id or uuid4().hex,
                "status": {"state": "TASK_STATE_SUBMITTED"}}
        entry = Entry(message_id, (text, context_id), task)
        self.entries[task_id] = self.messages[message_id] = entry
        entry.job = asyncio.create_task(self._run(entry))
        return entry

    def _finish(self, entry, state, **extra):
        if entry.expires != float("inf"):
            return  # Cancellation wins over a late handler result.
        entry.task = {**entry.task, "status": {"state": state}, **extra}
        entry.expires = time.monotonic() + self.retention

    async def _run(self, entry):
        entry.task = {**entry.task, "status": {"state": "TASK_STATE_WORKING"}}
        try:
            text = await asyncio.wait_for(self.handler(entry.request[0]), self.timeout)
            self._finish(entry, "TASK_STATE_COMPLETED", artifacts=artifacts(text))
        except asyncio.CancelledError:
            self._finish(entry, "TASK_STATE_CANCELED")
        except Exception:
            self._finish(entry, "TASK_STATE_FAILED")

    def get(self, task_id):
        self._prune()
        entry = self.entries.get(task_id)
        if not entry:
            raise RpcError(-32001, "Task not found")
        return entry

    def cancel(self, task_id):
        entry = self.get(task_id)
        if entry.expires != float("inf"):
            raise RpcError(-32002, "Task not cancelable")
        self._finish(entry, "TASK_STATE_CANCELED")
        entry.job.cancel()
        return entry.task

    async def send_message(self, message_id, text, context_id, *, immediate):
        entry = self.submit(message_id, text, context_id)
        if not immediate:
            await asyncio.wait({entry.job})
        return entry.task

    async def get_task(self, task_id):
        return self.get(task_id).task

    async def cancel_task(self, task_id):
        return self.cancel(task_id)

    async def close(self):
        jobs = [e.job for e in self.entries.values() if not e.job.done()]
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
