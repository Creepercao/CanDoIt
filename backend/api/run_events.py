"""Asynchronous run API — submit a run, then tail its events.

This is the queue-facing half of the chat surface.  It exists so a long run is
no longer bound to the HTTP connection that started it:

* ``POST /runs``                     submit a run, return its id immediately
* ``GET  /runs/{run_id}/events``     SSE tail, resumable via ``Last-Event-ID``
* ``GET  /runs/{run_id}/status``     running / done / error
* ``POST /runs/{run_id}/approvals/{approval_id}``  answer a graph interrupt

The stream is backed by :mod:`backend.mq.bus`, so reconnecting with the id of
the last frame received replays exactly the missed events.  Both execution
modes (``inline`` background task and Celery worker) publish to the same bus,
which is why resume works in either one.
"""
from __future__ import annotations

import json
import logging
import re
from typing import AsyncGenerator

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.mq import get_event_bus
from backend.mq.decisions import get_approval_store
from backend.mq.dispatch import dispatch_run

logger = logging.getLogger("api.runs_async")

# asyncio keeps only a weak reference to tasks, so a fire-and-forget inline run
# can be garbage collected mid-flight. Hold a strong reference until it ends.
_BACKGROUND_TASKS: set = set()

router = APIRouter()


class AsyncRunRequest(BaseModel):
    """Same shape as a chat request, minus the streaming flag."""

    message: str
    chat_model_id: str = ""
    image_model_id: str = ""
    video_model_id: str = ""
    session_id: str = ""
    history: list = []


class ApprovalDecision(BaseModel):
    approved: bool
    decided_by: str = "human"
    note: str = ""


def _sse(event: str, data: dict, event_id: str = "") -> str:
    lines = []
    if event_id:
        lines.append(f"id: {event_id}")
    lines.append(f"event: {event}")
    lines.append(f"data: {json.dumps(data, ensure_ascii=False, default=str)}")
    return "\n".join(lines) + "\n\n"


@router.post("/runs")
async def create_run(req: AsyncRunRequest):
    """Enqueue a run and return immediately with its id."""
    from backend.api.chat import ChatRequest, _make_state

    chat_req = ChatRequest(
        message=req.message,
        chat_model_id=req.chat_model_id,
        image_model_id=req.image_model_id,
        video_model_id=req.video_model_id,
        session_id=req.session_id,
        history=req.history,
        stream=True,
    )
    state = _make_state(chat_req, skip_synthesizer=False)
    run_id = state.get("run_id", "")
    if not run_id:
        raise HTTPException(status_code=500, detail="run id allocation failed")

    bus = get_event_bus()
    try:
        reservation = await bus.prepare_run(run_id)
    except Exception as exc:
        logger.exception("Could not reserve run %s", run_id)
        raise HTTPException(status_code=503, detail="Run storage unavailable") from exc
    if reservation is None:
        raise HTTPException(status_code=409, detail="Run already exists")
    cancel_token, state["_dispatch_id"] = reservation
    state["_dispatch_backend"] = bus.backend

    task_id = await dispatch_run(run_id, state)
    if task_id is None:
        # Inline mode: drive it in the background, events still go to the bus.
        import asyncio

        task = asyncio.create_task(
            _run_inline(run_id, state),
            name=f"inline-run:{run_id}",
        )
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_BACKGROUND_TASKS.discard)
        logger.info("Run %s started inline", run_id)

    return {"run_id": run_id, "task_id": task_id, "cancel_token": cancel_token,
            "mode": "celery" if task_id else "inline"}


@router.post("/runs/{run_id}/cancel")
async def cancel_run(run_id: str, x_cancel_token: str = Header(default="")):
    bus = get_event_bus()
    if not await bus.request_cancel(run_id, x_cancel_token):
        raise HTTPException(status_code=403, detail="Invalid cancellation token")
    status = await bus.status(run_id)
    return {"run_id": run_id, "status": "cancelling" if status == "running" else status}


async def _run_inline(run_id: str, state: dict) -> None:
    """Background driver shared with the Celery worker path."""
    from backend.mq.worker import run_in_worker

    try:
        await run_in_worker(state)
    except Exception:
        logger.exception("Inline run %s failed", run_id)


@router.get("/runs/{run_id}/events")
async def run_events(run_id: str, last_id: str = "", last_event_id: str = Header(default="")):
    """Tail a run's event stream, resumable from ``last_id``.

    The ``id:`` field on each frame lets ``EventSource`` reconnect on its own
    and send ``Last-Event-ID`` — clients that do not use EventSource can pass
    ``?last_id=`` explicitly.
    """
    # EventSource reuses the initial query string when reconnecting. The new
    # browser cursor must take precedence over that original starting point.
    cursor = last_event_id or last_id or "0-0"
    if not re.fullmatch(r"0|[0-9]{1,20}-[0-9]{1,20}", cursor):
        raise HTTPException(status_code=400, detail="Invalid event cursor")
    bus = get_event_bus()
    if await bus.status(run_id) == "unknown":
        raise HTTPException(status_code=404, detail="Run unavailable or expired")
    incomplete = await bus.replay_may_be_incomplete(run_id, cursor)

    async def generate() -> AsyncGenerator[str, None]:
        try:
            async for item in bus.stream(run_id, cursor):
                event = item.get("event", "")
                if event == "heartbeat":
                    yield ": heartbeat\n\n"
                    continue
                yield _sse(event, item.get("data") or {}, item.get("id", ""))
        except Exception as exc:  # a broken client must not spam the log
            logger.debug("Run stream %s ended: %s", run_id, exc)

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
            "X-Run-History": "partial" if incomplete else "available",
        },
    )


@router.get("/runs/{run_id}/status")
async def run_status(run_id: str):
    """Current status plus the id of the newest event."""
    bus = get_event_bus()
    return {
        "run_id": run_id,
        "status": await bus.status(run_id),
        "dispatch_pending": await bus.dispatch_pending(run_id),
        "latest_event_id": await bus.latest_id(run_id),
        "backend": bus.backend,
    }


@router.post("/runs/{run_id}/approvals/{approval_id}")
async def submit_approval(run_id: str, approval_id: str, decision: ApprovalDecision):
    """Answer a graph interrupt so the paused run can resume."""
    store = get_approval_store()
    recorded = await store.decide_pending(approval_id, {
        "approved": decision.approved,
        "decided_by": decision.decided_by,
        "note": decision.note,
    }, run_id=run_id)
    if not recorded:
        raise HTTPException(status_code=409, detail="审批已处理、已过期或与当前运行不匹配")
    logger.info(
        "Approval %s for run %s: %s",
        approval_id, run_id, "approved" if decision.approved else "rejected",
    )
    return {"approval_id": approval_id, "status": "recorded"}
