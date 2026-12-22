"""Local task mailbox. Only plain worker results enter the graph checkpoint."""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Awaitable, Callable

from .events import CollaborationEvents
from .guard import DeliveryGuard, LocalCallError
from .models import AgentCard, Artifact, Message, Task


_current: ContextVar[AgentContext | None] = ContextVar("local_agent", default=None)


def current_context() -> AgentContext | None:
    return _current.get()


@dataclass
class AgentContext:
    _bus: LocalBus
    agent: str
    task_id: str
    path: tuple[str, ...]
    incoming: Message | None = None
    _response: dict | None = None
    span_id: str = ""
    last_request_id: str = ""

    def record_decision(self, row: dict) -> None:
        self._bus.events.decision(self.agent, self.task_id, row)

    def has_completed(self, agent: str) -> bool:
        """Whether this branch has a finished upstream task for an agent."""
        return agent in self._bus.completed

    def discover(self, query: str = "") -> list[AgentCard]:
        term = query.casefold()
        return [
            card for card in self._bus.cards.values()
            if (self._bus.guard.routes is None or card.name in self._bus.guard.routes.get(self.agent, ()))
            and term in f"{card.name} {card.display_name} {card.description}".casefold()
        ]

    async def send(self, receiver: str, content: str, *, data=None, timeout=60, request_id=None) -> str:
        """Wait for delivery and handling, discard the response and return the sent id."""
        response = await self._call(receiver, "send", Task(content, data or {}), timeout, request_id)
        return response.reply_to

    async def ask(self, receiver: str, content: str, *, data=None, timeout=60, request_id=None) -> Message:
        return await self._call(receiver, "ask", Task(content, data or {}), timeout, request_id)

    async def delegate(self, receiver: str, task: Task | dict, *, timeout=60) -> Message:
        if isinstance(task, dict):
            task = Task(**{k: task[k] for k in ("prompt", "data", "id") if k in task})
        return await self._call(receiver, "delegate", task, timeout)

    async def request_revision(self, receiver: str, task: Task, *, timeout=60) -> Message:
        return await self._call(receiver, "revision", task, timeout)

    async def reply(self, message: Message, result: dict | str) -> dict:
        """Stage one explicit response for review and delivery when the worker exits."""
        if message is not self.incoming or message is None or message.kind == "send":
            raise LocalCallError("No matching request to reply to")
        if self._response is not None:
            raise LocalCallError("Request already answered")
        self._response = result if isinstance(result, dict) else {"text": result}
        return self._response

    async def _call(self, receiver, kind, task, timeout, request_id=None) -> Message:
        if receiver not in self._bus.cards:
            raise LocalCallError(f"Unknown or disabled agent: {receiver}")
        if request_id is not None:
            task = replace(task, id=request_id)
        if not isinstance(task.id, str) or not task.id.strip() or len(task.id) > 128:
            raise LocalCallError("Invalid request ID", code="invalid_id")
        request = Message(
            self._bus.run_id, self.agent, receiver, self.task_id, deepcopy(task), kind,
            message_id=f"request:{task.id}",
        )
        self.last_request_id = request.message_id
        from backend.observability import current_trace
        from backend.observability.chain import KIND_A2A, RunChain

        trace = current_trace()
        chain = trace.chain if trace else RunChain.disabled()
        span = chain.start(
            KIND_A2A, kind, agent=receiver, parent_id=self.span_id, run_id=request.run_id,
            sender=self.agent, task_id=task.id, parent_task_id=self.task_id,
            message_id=request.message_id,
        )
        def finish(phase, **kwargs):
            self._bus.events.delivery(request, span.span_id, phase,
                                      duration_ms=round(span.duration * 1000), **kwargs)

        self._bus.events.delivery(request, span.span_id, "requested")
        try:
            reply = await asyncio.wait_for(
                self._bus.request(request, self.path, span.span_id), min(60, timeout)
            )
        except asyncio.TimeoutError:
            self._bus.guard.audit(request, "timeout")
            chain.finish(span, status="failed", error="timeout")
            finish("timeout")
            raise
        except asyncio.CancelledError:
            chain.finish(span, status="cancelled")
            finish("cancelled")
            raise
        except Exception as exc:
            chain.finish(span, status="failed", error=type(exc).__name__)
            code = exc.code if isinstance(exc, LocalCallError) else ""
            if code in {"blocked", "approval", "cycle", "depth", "budget", "conflict"}:
                finish("blocked", reason=code)
            else:
                finish("failed")
            raise
        from backend.safety.policy import output_has_error
        failed = output_has_error(reply.artifact.data)
        chain.finish(span, status="failed" if failed else "ok",
                     error="worker returned error" if failed else "",
                     reply_id=reply.message_id, reply_to=reply.reply_to,
                     artifact=reply.artifact.name, result_keys=sorted(map(str, reply.artifact.data)))
        finish("failed" if failed else ("delivered" if kind == "send" else "reply"), reply=reply)
        return reply


class LocalBus:
    """One dispatcher starts independent handlers even for already completed agents."""

    def __init__(self, run_id: str, cards: dict[str, AgentCard],
                 handle: Callable[[Message], Awaitable[dict | None]],
                 review: Callable[[Message, dict], dict] | None = None, *,
                 completed: frozenset[str] = frozenset(), guard: DeliveryGuard | None = None):
        self.guard = guard or DeliveryGuard()
        self.events = CollaborationEvents(run_id)
        self.run_id = run_id
        self.cards = cards
        self.completed = completed
        self._handle = handle
        self._review = review
        self._queue = asyncio.Queue()
        self._dispatcher = None
        self._jobs: set[asyncio.Task] = set()

    @contextmanager
    def bind(self, agent: str, task_id: str, path=(), incoming=None):
        ctx = AgentContext(self, agent, task_id, path + (agent,), incoming)
        token = _current.set(ctx)
        try:
            yield ctx
        finally:
            _current.reset(token)

    async def __aenter__(self):
        self._dispatcher = asyncio.create_task(self._dispatch())
        return self

    async def __aexit__(self, *_):
        tasks = [self._dispatcher, *self._jobs]
        self._dispatcher = None
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        while not self._queue.empty():
            _, _, _, future = self._queue.get_nowait()
            future.cancel()
        await self.events.flush()

    async def request(self, message: Message, path: tuple[str, ...], span_id="") -> Message:
        if not self._dispatcher or message.run_id != self.run_id:
            raise LocalCallError("Inactive or mismatched run")
        if message.receiver not in self.cards:
            raise LocalCallError("Unknown or disabled agent")
        request = deepcopy(message)
        return await self.guard.dispatch(
            request, path, lambda: self._enqueue(request, path, span_id),
        )

    async def _enqueue(self, message, path, span_id):
        future = asyncio.get_running_loop().create_future()
        self._queue.put_nowait((message, path, span_id, future))
        return await future

    async def _dispatch(self):
        while True:
            message, path, span_id, future = await self._queue.get()
            if future.done():
                continue
            job = asyncio.create_task(self._deliver(message, path, span_id))
            self._jobs.add(job)
            job.add_done_callback(self._jobs.discard)
            job.add_done_callback(lambda done, f=future: self._finish(done, f))
            future.add_done_callback(lambda f, j=job: j.cancel() if f.cancelled() else None)

    @staticmethod
    def _finish(job, future):
        if job.cancelled():
            future.cancel()
        elif (error := job.exception()) is not None:
            if not future.done():
                future.set_exception(error if isinstance(error, LocalCallError) else LocalCallError(str(error)))
        elif not future.done():
            future.set_result(job.result())

    async def _deliver(self, request, path, span_id):
        self.events.delivery(request, span_id, "received")
        with self.bind(request.receiver, request.task.id, path, request) as ctx:
            ctx.span_id = span_id
            result = await self._handle(request)
            if ctx._response is not None:
                result = ctx._response
        if request.kind == "send" and result is None:
            result = {}
        if not isinstance(result, dict):
            raise LocalCallError("Expected a worker result dictionary")
        if self._review:
            result = self._review(request, result)
        return Message(
            self.run_id, request.receiver, request.sender, request.parent_task_id,
            request.task, "reply", reply_to=request.message_id,
            artifact=Artifact(self.cards[request.receiver].result_key, deepcopy(result)),
        )
