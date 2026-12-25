"""Celery worker entry point for ``MQ_BACKEND=celery``.

The worker owns the whole run when dispatched: it drives the graph, publishes
every event to the bus, and (unlike the inline path) also performs synthesis
and emits the terminal ``final``/``done`` frames — because no HTTP request is
alive to do it.

Windows note: Celery's default prefork pool is unavailable there.  Run the
worker with ``--pool=solo`` (or ``threads``); see ``docker-compose.yml`` and
the README for the exact command.
"""
from __future__ import annotations

import asyncio
import functools
import logging

logger = logging.getLogger("mq.worker")


def bootstrap() -> None:
    """Load agent skills into the registry inside a fresh worker process."""
    try:
        from backend.skills.registry import skill_registry

        skill_registry.discover()
    except Exception as exc:  # registry discovery is best-effort
        logger.warning("Skill registry bootstrap failed: %s", exc)


async def run_in_worker(payload: dict) -> dict:
    """Drive one run inside the worker and publish its terminal frames."""
    from backend.mq import get_event_bus
    from backend.observability import save_run, track_run

    bus = get_event_bus()
    run_id = payload.get("run_id", "")
    # Direct graph callers use RunClaim. API jobs additionally arbitrate
    # cancellation, trace writes and synthesis before creating a trace.
    if "_dispatch_id" in payload or "_dispatch_backend" in payload:
        payload = dict(payload)
        ticket = payload.pop("_dispatch_id", "")
        if payload.pop("_dispatch_backend", None) != bus.backend:
            raise RuntimeError("Worker run storage does not match dispatcher")
        if not await bus.take_dispatch(run_id, ticket):
            return {"run_id": run_id, "terminal": "duplicate"}
    result = {}
    trace = None
    try:
        with track_run(run_id, session_id=payload.get("session_id", ""),
                       request=payload.get("user_request", "")) as trace:
            if await bus.cancel_requested(run_id):
                if await bus.status(run_id) in {"done", "error", "cancelled"}:
                    result = {"run_id": run_id, "terminal": "duplicate"}
                    return result
                raise asyncio.CancelledError
            job = asyncio.create_task(_drive(payload, bus, run_id, trace))
            watcher = asyncio.create_task(_watch_cancel(job, bus, run_id))
            try:
                result = await job
            finally:
                watcher.cancel()
                await asyncio.gather(watcher, return_exceptions=True)
        return result
    except asyncio.CancelledError:
        if trace:
            trace.note(status="cancelled")
        if await bus.status(run_id) != "cancelled":
            await bus.publish(run_id, "error", {"error": "run cancelled"})
            await bus.mark(run_id, "cancelled")
        if await bus.cancel_requested(run_id):
            return {"run_id": run_id, "terminal": "cancelled"}
        raise
    except Exception as exc:
        logger.exception("Async run failed")
        if trace:
            trace.note(status="failed")
        await bus.publish(run_id, "error", {"error": str(exc)})
        await bus.mark(run_id, "error", str(exc))
        raise
    finally:
        if trace and result.get("terminal") != "duplicate":
            try:
                save_run(trace.to_dict())
            except Exception:
                logger.warning("Could not save run %s", run_id)


async def _watch_cancel(job, bus, run_id):
    while not job.done():
        await asyncio.sleep(0.5)
        try:
            if await bus.cancel_requested(run_id):
                job.cancel()
                return
        except Exception:
            logger.warning("Cancellation check unavailable for %s", run_id)


async def _drive(payload, bus, run_id, trace):
    from backend.agents.runner import stream_run
    from backend.api.chat import ChatRequest, _finish_trace, _remember, get_audit_log
    from backend.observability import KIND_MEMORY, KIND_SYNTH

    labels: dict[str, str] = {}
    try:
        from backend.skills.registry import skill_registry

        labels = {
            name: skill.display_name
            for name, skill in skill_registry.get_enabled().items()
        }
    except Exception:
        labels = {}

    final_state: dict = dict(payload)
    async for event in stream_run(payload, labels):
        if event.get("event") == "_agent_loop_done":
            final_state = event["data"].get("state") or final_state

    if final_state.get("_duplicate_run"):
        # Never mark the owner's stream done or publish a second answer.
        return {"run_id": run_id, "terminal": "duplicate", "reason": final_state["_stopped_reason"]}
    _finish_trace(trace, final_state)
    if final_state.get("_run_failed"):
        # The graph driver has already published the error and marked the run.
        trace.note(status="failed")
        return {"run_id": run_id, "terminal": "error"}
    response = final_state.get("final_response") or ""

    # Direct replies already published ``final``/``done`` inside the graph.
    # Publishing again would make the client render the answer twice.
    if final_state.get("_terminal_emitted"):
        await bus.mark(run_id, "done")
        return {"run_id": run_id, "response_chars": len(response), "terminal": "graph"}

    memory = {}
    if not response and not final_state.get("_skip_synthesizer"):
        with trace.chain.span(KIND_SYNTH, "synthesizer 综合汇总") as span:
            response = await _synthesize(final_state, bus, run_id)
            span.set(chars=len(response))
        trace.note(response_chars=len(response))
        req = ChatRequest(message=payload.get("user_request", ""),
                          chat_model_id=payload.get("chat_model_id", ""),
                          session_id=payload.get("session_id", ""))
        with trace.chain.span(KIND_MEMORY, "抽取长期记忆") as span:
            memory = await _remember(req, {**final_state, "final_response": response})
            span.set(stored=len(memory.get("stored", [])), pending=len(memory.get("pending", [])))
        try:
            get_audit_log().record("run.delivered", run_id=run_id, session_id=req.session_id,
                                   stage="deliver", actor="orchestrator", decision="allow",
                                   severity="info", message="最终回复已交付",
                                   details={"response_chars": len(response),
                                            "verification_status": (final_state.get("_verification") or {}).get("status", "")})
        except Exception:
            logger.warning("Delivery audit unavailable")

    collected_html = final_state.get("_collected_html") or []
    verification = final_state.get("_verification") or {}

    await bus.publish(run_id, "final", {
        "response": response,
        "chart_results": final_state.get("chart_results", []),
        "image_results": final_state.get("image_results", []),
        "html_results": collected_html,
        "run_id": run_id,
        "safety": final_state.get("_safety") or {},
        "verification": verification,
        "usage": trace.usage(),
        "memory": memory,
        "safety_blocks": final_state.get("safety_blocks") or [],
        "recalled_memories": final_state.get("_recalled_memories", []),
    })
    await bus.publish(run_id, "done", {})
    await bus.mark(run_id, "done")

    return {"run_id": run_id, "response_chars": len(response)}


async def _synthesize(state: dict, bus, run_id: str) -> str:
    """Stream the final answer, publishing token events as they arrive."""
    from langchain_core.messages import HumanMessage

    from backend.api.chat import _build_synth_prompt
    from backend.models.provider import create_chat_model

    prompt = _build_synth_prompt(
        state.get("user_request", ""), state, state.get("messages") or []
    )
    model = create_chat_model(
        model_id=state.get("chat_model_id") or "deepseek-ai/DeepSeek-V3",
        temperature=0.7,
        max_tokens=4096,
        provider_config=None,
    )

    chunks: list[str] = []
    async for chunk in model.astream([HumanMessage(content=prompt)]):
        text = chunk.content if hasattr(chunk, "content") else str(chunk)
        if text:
            chunks.append(text)
            await bus.publish(run_id, "token", {"text": text})

    from backend.agents.a2a.collaboration import gap_notice
    notice = gap_notice(state)
    if notice:
        chunks.append(notice)
        await bus.publish(run_id, "token", {"text": notice})
    return "".join(chunks)


def run_sync(payload: dict) -> dict:
    """Blocking wrapper for Celery tasks.

    Skill discovery is per-process work, so it runs once per worker rather than
    on every task.
    """
    _ensure_bootstrap()
    return asyncio.run(_run_isolated(payload))


async def _run_isolated(payload):
    from backend.mq.bus import worker_bus
    from backend.mq.decisions import worker_approvals

    async with worker_bus(), worker_approvals():
        return await run_in_worker(payload)


@functools.lru_cache(maxsize=1)
def _ensure_bootstrap() -> bool:
    bootstrap()
    return True
