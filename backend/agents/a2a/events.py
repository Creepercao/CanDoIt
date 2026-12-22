"""Publish only correlation metadata, never prompts, results or exception text."""
from __future__ import annotations

import asyncio
import logging
import time
import uuid
from collections import deque

from backend.mq import get_event_bus
from backend.observability import current_trace
from backend.safety.redact import redact

logger = logging.getLogger(__name__)
HISTORY_LIMIT = 900


class CollaborationEvents:
    def __init__(self, run_id: str):
        self.run_id = run_id
        self._pending = deque()
        self._publisher = None

    def delivery(self, request, span_id, phase, *, duration_ms=None, reply=None, reason=""):
        if not span_id:
            return
        item = dict(event_id=f"{span_id}:{phase}", span_id=span_id, phase=phase,
                    kind=request.kind, sender=request.sender, receiver=request.receiver,
                    parent_task_id=request.parent_task_id, task_id=request.task.id,
                    message_id=request.message_id)
        if duration_ms is not None:
            item["duration_ms"] = duration_ms
        if reply:
            item.update(reply_id=reply.message_id, reply_to=reply.reply_to)
        if reason:
            item["reason"] = reason
        self._emit(item)

    def decision(self, agent, task_id, row):
        tokens = row.get("tokens")
        self._emit(dict(event_id=uuid.uuid4().hex, kind="decision", phase="round",
                        sender=agent, task_id=task_id, round=row["round"],
                        tokens=tokens if type(tokens) is int and tokens >= 0 else None,
                        duration_ms=row["duration_ms"]))

    def _emit(self, item):
        if not self.run_id:
            return
        data = redact(dict(item, run_id=self.run_id, timestamp_ms=int(time.time() * 1000)))
        trace = current_trace()
        if trace and trace.run_id == self.run_id:
            history = trace.extra.setdefault("collaboration_events", [])
            if len(history) < HISTORY_LIMIT:
                history.append(data)
            else:
                trace.extra["collaboration_truncated"] = True
        # Serialise writes without charging Redis latency to a peer's timeout.
        self._pending.append(data)
        if not self._publisher or self._publisher.done():
            self._publisher = asyncio.create_task(self._drain())

    async def _drain(self):
        while self._pending:
            data = self._pending.popleft()
            try:
                await get_event_bus().publish(self.run_id, "a2a", data)
            except Exception:
                logger.warning("A2A event publish failed")

    async def flush(self):
        if self._publisher:
            try:
                await asyncio.wait_for(self._publisher, 2)
            except asyncio.TimeoutError:
                logger.warning("A2A event flush timed out")
