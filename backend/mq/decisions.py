"""Approval decisions for graph interrupts.

When the graph calls ``interrupt()`` the run pauses *inside* the checkpointer,
not inside a coroutine holding an ``asyncio.Event``.  Something outside must
therefore hand the decision back.  That something is this store:

* ``put``   — called by the approval REST endpoint (possibly another process)
* ``wait``  — called by the run driver, which then resumes the graph

Redis makes the hand-off work across processes (API process approves, Celery
worker resumes).  The in-process ``asyncio.Event`` only shortens the polling
latency for the single-process case.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

logger = logging.getLogger("mq.decisions")

try:
    import redis.asyncio as aioredis

    REDIS_AVAILABLE = True
except ImportError:  # pragma: no cover
    aioredis = None  # type: ignore[assignment]
    REDIS_AVAILABLE = False


DECISION_TTL_SECONDS = int(os.environ.get("MQ_APPROVAL_TTL_SECONDS", "900"))


def _key(approval_id: str) -> str:
    return f"run:approval:{approval_id}"


PENDING_PREFIX = "run:pending:"


def _pending_key(approval_id: str) -> str:
    return f"{PENDING_PREFIX}{approval_id}"


class ApprovalStore:
    """Stores human decisions keyed by approval id."""

    def __init__(self, redis_url: str = "") -> None:
        self._redis = None
        self._memory: dict[str, dict[str, Any]] = {}
        self._events: dict[str, asyncio.Event] = {}
        self._pending: dict[str, dict[str, Any]] = {}

        url = redis_url or os.environ.get("REDIS_URL", "")
        if REDIS_AVAILABLE and url:
            try:
                self._redis = aioredis.from_url(url, decode_responses=True)
            except Exception as exc:  # pragma: no cover
                logger.warning("Approval store falling back to memory: %s", exc)
                self._redis = None

    @property
    def backend(self) -> str:
        return "redis" if self._redis is not None else "memory"

    def _event(self, approval_id: str) -> asyncio.Event:
        event = self._events.get(approval_id)
        if event is None:
            event = asyncio.Event()
            self._events[approval_id] = event
        return event

    async def put(self, approval_id: str, decision: dict) -> None:
        """Record a decision and wake any local waiter."""
        payload = json.dumps(decision, ensure_ascii=False, default=str)
        if self._redis is not None:
            try:
                await self._redis.setex(_key(approval_id), DECISION_TTL_SECONDS, payload)
            except Exception as exc:
                logger.warning("Approval put failed, using memory: %s", exc)
                self._memory[approval_id] = decision
        else:
            self._memory[approval_id] = decision
        self._event(approval_id).set()

    async def decide_pending(self, approval_id: str, decision: dict, *, run_id: str | None = None) -> bool:
        """Consume a pending interrupt once, atomically with publishing the answer."""
        pending = _pending_key(approval_id)
        if self._redis is not None:
            from redis.exceptions import WatchError

            try:
                async with self._redis.pipeline() as pipe:
                    await pipe.watch(pending)
                    raw = await pipe.get(pending)
                    meta = json.loads(raw) if raw else None
                    if not meta or (run_id is not None and meta.get("run_id") != run_id):
                        return False
                    payload = json.dumps({**decision, "run_id": meta["run_id"]})
                    pipe.multi()
                    pipe.setex(_key(approval_id), DECISION_TTL_SECONDS, payload)
                    pipe.delete(pending)
                    await pipe.execute()
            except WatchError:
                return False
        else:
            meta = self._pending.get(approval_id)
            if not meta or (run_id is not None and meta.get("run_id") != run_id):
                return False
            self._pending.pop(approval_id)
            self._memory[approval_id] = {**decision, "run_id": meta["run_id"]}
        waiter = self._events.get(approval_id)
        if waiter:
            waiter.set()
        return True

    async def get(self, approval_id: str) -> dict | None:
        if self._redis is not None:
            try:
                raw = await self._redis.get(_key(approval_id))
                if raw:
                    return json.loads(raw)
            except Exception as exc:
                logger.warning("Approval get failed, using memory: %s", exc)
        return self._memory.get(approval_id)

    async def wait(self, approval_id: str, timeout: float | None = None) -> dict | None:
        """Block until a decision arrives (or the timeout expires)."""
        deadline = time.monotonic() + (timeout or DECISION_TTL_SECONDS)

        decision = await self.get(approval_id)
        if decision is not None:
            return decision

        event = self._event(approval_id)
        while time.monotonic() < deadline:
            remaining = min(0.5, max(0.0, deadline - time.monotonic()))
            try:
                await asyncio.wait_for(event.wait(), timeout=remaining)
            except asyncio.TimeoutError:
                pass
            decision = await self.get(approval_id)
            if decision is not None:
                return decision
            if event.is_set():
                event.clear()

        return None

    async def forget(self, approval_id: str) -> None:
        if self._redis is not None:
            try:
                await self._redis.delete(_key(approval_id), _pending_key(approval_id))
            except Exception:  # pragma: no cover
                pass
        self._memory.pop(approval_id, None)
        self._events.pop(approval_id, None)
        self._pending.pop(approval_id, None)

    # ── pending interrupts ──────────────────────────────────────────

    async def register(self, approval_id: str, meta: dict) -> None:
        """Record an interrupt that is waiting for a human *right now*.

        Decisions are written by the answerer, so without this registry a
        client that reloads its page has no way to discover an approval that is
        still outstanding — the run just looks stuck.
        """
        payload = json.dumps(meta, ensure_ascii=False, default=str)
        if self._redis is not None:
            try:
                await self._redis.setex(
                    _pending_key(approval_id), DECISION_TTL_SECONDS, payload
                )
                return
            except Exception as exc:
                logger.warning("Approval register failed, using memory: %s", exc)
        self._pending[approval_id] = dict(meta)

    async def resolve(self, approval_id: str) -> None:
        """Drop a pending interrupt once its decision has been delivered."""
        if self._redis is not None:
            try:
                await self._redis.delete(_pending_key(approval_id))
            except Exception:  # pragma: no cover
                pass
        self._pending.pop(approval_id, None)

    async def pending(self) -> list[dict]:
        """Interrupts still waiting for an answer (oldest key order aside)."""
        if self._redis is not None:
            try:
                items: list[dict] = []
                async for key in self._redis.scan_iter(match=f"{PENDING_PREFIX}*"):
                    raw = await self._redis.get(key)
                    if not raw:
                        continue
                    try:
                        item = json.loads(raw)
                    except ValueError:
                        continue
                    item.setdefault("approval_id", key[len(PENDING_PREFIX):])
                    items.append(item)
                return items
            except Exception as exc:
                logger.warning("Approval pending scan failed, using memory: %s", exc)
        return [dict(item) for item in self._pending.values()]


_store = ApprovalStore()
_worker_store: ContextVar[ApprovalStore | None] = ContextVar("worker_store", default=None)


@asynccontextmanager
async def worker_approvals():
    if _store.backend == "memory":
        yield
        return
    store = ApprovalStore()
    token = _worker_store.set(store)
    try:
        yield
    finally:
        _worker_store.reset(token)
        if store._redis is not None:
            try:
                await store._redis.aclose()
            except Exception:
                logger.warning("Approval store cleanup failed")


def get_approval_store() -> ApprovalStore:
    return _worker_store.get() or _store
