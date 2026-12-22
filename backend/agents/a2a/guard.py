"""One event-loop-local delivery ledger shared by all branches of a run."""
from __future__ import annotations

import asyncio
import json
import os
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass

from .models import Message


class LocalCallError(RuntimeError):
    """A peer was unavailable, rejected the request or could not complete it."""

    def __init__(self, message, *, code="unavailable"):
        super().__init__(message)
        self.code = code


PEERS = {
    "research": ("analyst",),
    "analyst": ("research",),
    "chart": ("research", "analyst"),
    "ppt_planner": ("research", "analyst"),
}


def allowed_routes():
    """A deployment may remove edges. Configuration cannot grant a new capability."""
    raw = os.getenv("AGENT_A2A_ROUTES")
    if raw is None:
        return PEERS.copy()
    try:
        routes = json.loads(raw)
    except ValueError:
        return {}
    if not isinstance(routes, dict):
        return {}
    return {name: tuple(p for p in peers if p in routes[name])
            for name, peers in PEERS.items() if isinstance(routes.get(name), list)}


def validate(message, routes):
    if message.receiver not in routes.get(message.sender, ()):
        raise LocalCallError("Agent route blocked", code="blocked")
    data = message.task.data
    fields = {"collaboration", "evidence"} if message.receiver == "analyst" else {"collaboration"}
    if (message.kind not in ("ask", "delegate", "send", "revision")
            or not isinstance(data, dict) or data.keys() - fields
            or type(data.get("collaboration", False)) is not bool
            or not isinstance(data.get("evidence", ""), str)
            or len(data.get("evidence", "")) > 5500
            or not isinstance(message.task.prompt, str) or len(message.task.prompt) > 4000):
        raise LocalCallError("Agent payload blocked", code="blocked")


@dataclass
class Delivery:
    request: Message
    job: asyncio.Task
    waiters: int = 0


class DeliveryGuard:
    def __init__(self, reviewer=None):
        self.reviewer = reviewer
        self.routes = allowed_routes() if reviewer else None
        self.deliveries = {}
        self.edges = Counter()
        try:
            self.max_depth = max(1, min(10, int(os.getenv("AGENT_A2A_MAX_DEPTH", "3"))))
        except ValueError:
            self.max_depth = 3

    def audit(self, msg, outcome):
        if self.reviewer:
            self.reviewer.record(
                "a2a.delivery", stage="action", target=msg.task.id, message=outcome,
                details={"message_id": msg.message_id, "parent_task_id": msg.parent_task_id,
                         "sender": msg.sender, "receiver": msg.receiver, "outcome": outcome},
            )

    def would_cycle(self, sender, receiver):
        pending, visited = [receiver], set()
        while pending:
            agent = pending.pop()
            if sender == agent:
                return True
            if agent not in visited:
                visited.add(agent)
                pending.extend(b for a, b in self.edges if a == agent)
        return False

    async def dispatch(self, msg, path, enqueue):
        try:
            if not path or path[-1] != msg.sender or msg.receiver in path:
                raise LocalCallError("Circular or invalid agent path", code="cycle")
            if len(path) > self.max_depth:
                raise LocalCallError("Agent depth exceeded", code="depth")
            if self.routes is not None:
                validate(msg, self.routes)
            existing = self.deliveries.get(msg.message_id)
            if existing:
                if existing.request != msg:
                    raise LocalCallError("Conflicting message ID", code="conflict")
                if existing.job.cancelled():
                    raise LocalCallError("Cancelled delivery cannot be replayed", code="cancelled")
                self.audit(msg, "duplicate")
            else:
                if self.would_cycle(msg.sender, msg.receiver):
                    raise LocalCallError("Circular agent wait", code="cycle")
                # No await between the check, registering the edge and reserving the ID.
                self.edges[msg.sender, msg.receiver] += 1
                job = asyncio.create_task(enqueue())
                existing = Delivery(deepcopy(msg), job)
                self.deliveries[msg.message_id] = existing
                job.add_done_callback(lambda done: self._complete(msg, done))
        except LocalCallError as exc:
            self.audit(msg, exc.code)
            raise

        existing.waiters += 1
        try:
            # A single caller timing out must not cancel another caller's delivery.
            return deepcopy(await asyncio.shield(existing.job))
        finally:
            existing.waiters -= 1
            if not existing.waiters and not existing.job.done():
                existing.job.cancel()
                await asyncio.gather(existing.job, return_exceptions=True)

    def _complete(self, msg, job):
        edge = msg.sender, msg.receiver
        self.edges[edge] -= 1
        if not self.edges[edge]:
            del self.edges[edge]
        if job.cancelled():
            self.audit(msg, "cancelled")
        else:
            exc = job.exception()
            self.audit(msg, getattr(exc, "code", "failed") if exc else "delivered")
