"""LangGraph orchestration backbone — hybrid mode.

Shape of the graph::

    START → memory → plan → review_plan → gate ⇄ execute
                                            gate → verify
                                            verify → remediate → gate
                                            verify → remediate → END

The executor dispatches a DAG in completion order. Human decisions always
pass through the checkpointed gate, never through a running worker.

Why approval is its own node
----------------------------
``interrupt()`` re-runs the interrupted node from its first line when resumed.
If approval sat inside the wave executor, resuming would replay a partially
finished wave.  ``gate_node`` therefore handles **one** pending approval per
visit and returns, so every resume lands on a stable, cheap position.  Approved
decisions are persisted in state (``_decisions``) and never asked twice.

Node signatures take ``dict``, not ``AgentState``
--------------------------------------------------
LangGraph inspects a node's parameter annotation and only passes the channels
that annotation declares.  Annotating nodes with the static ``AgentState``
silently dropped dynamically declared channels (custom skills' ``*_results``),
so the nodes are annotated ``dict`` and the graph schema is built at compile
time by :func:`_state_schema`.

Synthesis is deliberately *not* a node: the stream runner keeps doing it so the
final answer is still streamed token by token (see ``agents.runner``).
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
import uuid
from collections import Counter
from contextlib import nullcontext
from typing import Any, Callable, TypedDict

from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt

from backend.agents import dag, orchestrator as orch
from backend.agents.a2a.runtime import wave_bus
from backend.agents.a2a import current_context
from backend.agents.a2a.collaboration import new_session
from backend.agents.builtin_workers import analyst_worker, chart_worker
from backend.mq import get_event_bus
from backend.safety.budget import RunBudget
from backend.safety.meter import ModelLimit, model_scope
from backend.safety.reviewer import SafetyReviewer

logger = logging.getLogger("agents.graph")


class AgentState(TypedDict, total=False):
    """Static part of the run state.

    ``total=False`` because a freshly planned run has none of the result keys.
    Custom skills add their own ``*_results`` channels at compile time; see
    :func:`_state_schema`.
    """

    # ── original orchestrator state ──
    messages: list
    user_request: str
    tasks: list
    plan_steps: list
    research_results: list
    analyst_results: list
    chart_results: list
    image_results: list
    video_results: list
    code_results: list
    skill_outputs: dict
    final_response: str
    chat_model_id: str
    image_model_id: str
    video_model_id: str
    router_model_id: str
    session_id: str
    run_id: str
    safety_blocks: list
    dropped_tasks: list
    _skip_synthesizer: bool
    _refused: bool
    _terminal_emitted: bool
    _stopped_reason: str
    _verification: dict
    _safety: dict
    _memories: str
    _recalled_memories: list

    # ── graph-internal bookkeeping ──
    _completed: list
    _task_status: dict
    _task_outputs: dict
    _collaboration: dict
    _pending_approval: dict
    _task_depths: dict
    _depth_base: int
    _decisions: dict
    _budget: dict
    _gate_stage: str
    _needs_remediation: bool
    _accumulated: dict
    _collected_html: list
    _streaming: bool
    _agent_labels: dict
    _policy_observation: dict


# ── run-scoped reviewer registry ───────────────────────────────────────

_REVIEWERS: dict[str, SafetyReviewer] = {}


def _reviewer_for(state: dict) -> SafetyReviewer:
    """Return this run's reviewer, rebuilt from the checkpointed budget.

    A resumed run may be served by a different process, so the reviewer cannot
    live only in a module dict — the budget counters ride along in state.
    """
    run_id = state.get("run_id") or ""
    reviewer = _REVIEWERS.get(run_id)
    if reviewer is not None:
        return reviewer

    budget = RunBudget.from_env()
    snapshot = state.get("_budget") or {}
    for key in ("steps", "waves", "replans", "llm_reviews", "retries"):
        if key in snapshot:
            try:
                setattr(budget, key, int(snapshot[key]))
            except (TypeError, ValueError):
                pass

    budget.started_at -= max(0.0, float(snapshot.get("elapsed_seconds", 0)))
    # Checkpoint recovery may tighten a limit but must never reset it to unlimited.
    for key in ("max_tokens", "max_cost_usd"):
        saved = snapshot.get(key, 0)
        if saved and (not getattr(budget, key) or saved < getattr(budget, key)):
            setattr(budget, key, saved)
    for key in ("model_limits", "peak_by_model", "peak_concurrency", "throttles", "queue_seconds",
                "tokens", "cost_usd", "denied_calls", "estimated_calls", "unpriced_calls"):
        if key in snapshot:
            setattr(budget, key, snapshot[key])
    reviewer = SafetyReviewer(
        run_id or "unknown-run",
        session_id=state.get("session_id", "") or "",
        streaming=bool(state.get("_streaming", True)),
        budget=budget,
        model_id=state.get("chat_model_id", "") or "",
    )
    _REVIEWERS[run_id] = reviewer
    return reviewer


def release_reviewer(run_id: str) -> None:
    """Drop the cached reviewer once a run is finished."""
    _REVIEWERS.pop(run_id, None)


def _budget_field(state: dict) -> dict:
    return {"_budget": _reviewer_for(state).budget.snapshot()}


# ── event publishing ───────────────────────────────────────────────────


async def _emit(state: dict, event: str, data: dict) -> None:
    """Publish one SSE-shaped event to the run's bus."""
    run_id = state.get("run_id") or ""
    if not run_id:
        return
    try:
        await get_event_bus().publish(run_id, event, data)
    except Exception as exc:  # never let telemetry break a run
        logger.debug("event publish failed (%s): %s", event, exc)


def _label(agent: str, state: dict) -> str:
    labels = state.get("_agent_labels") or {}
    return labels.get(agent, agent)


# ── execution chain wiring ─────────────────────────────────────────────
#
# The run's root span is opened by the driver (it owns the run lifetime) and
# its id is published here, because graph nodes are separate functions that
# cannot receive it as an argument.

_RUN_SPANS: dict[str, str] = {}


def set_run_span(run_id: str, span_id: str) -> None:
    _RUN_SPANS[run_id] = span_id


def clear_run_span(run_id: str) -> None:
    _RUN_SPANS.pop(run_id, None)


def _root(state: dict) -> str:
    return _RUN_SPANS.get(state.get("run_id", ""), "")


def _chain():
    """Active run chain, or a no-op chain when tracing is off."""
    try:
        from backend.observability import current_trace
        from backend.observability.chain import RunChain

        trace = current_trace()
        return trace.chain if trace is not None else RunChain.disabled()
    except Exception:
        from backend.observability.chain import RunChain

        return RunChain.disabled()


# ── helpers borrowed from the original generator ───────────────────────


def _tasks(state: dict) -> list[dict]:
    tasks = state.get("tasks") or []
    if "_task_status" in state:
        return tasks
    return dag.resolve(dag.normalize(tasks), orch._agent_deps)


def _completed_ids(state: dict) -> set[str]:
    return {str(x) for x in (state.get("_completed") or [])}


def _refusal(state: dict, decision, note: str = "") -> dict:
    text = orch._refusal_text(decision, note if note != "被安全策略拦截" else "")
    reviewer = _reviewer_for(state)
    return {
        "final_response": text,
        "_refused": True,
        "_task_status": {t["id"]: "rejected" for t in state.get("tasks", [])},
        "_stopped_reason": f"计划审查未通过（{note or decision.summary}）",
        "_safety": reviewer.summary(),
        **_budget_field(state),
    }


def _answer_approved(answer: Any) -> bool:
    """Interpret a resume payload for an approval interrupt."""
    if isinstance(answer, bool):
        return answer
    if isinstance(answer, dict):
        for key in ("approved", "allow", "ok"):
            if key in answer:
                return bool(answer[key])
        decision = str(answer.get("decision", "")).lower()
        if decision:
            return decision in ("approve", "approved", "allow", "allowed")
    return False


# ── nodes ──────────────────────────────────────────────────────────────


async def memory_node(state: dict) -> dict:
    """Recall cross-session memories so planning respects preferences."""
    await _emit(state, "phase", {"phase": "supervisor", "message": "analyzing request..."})

    block = ""
    recalled: list = []
    chain = _chain()
    from backend.observability import KIND_MEMORY

    with chain.span(KIND_MEMORY, "召回长期记忆", parent_id=_root(state)) as mem_span:
        try:
            from backend.memory import get_memory_store, memory_enabled

            if memory_enabled():
                block, recalled = await get_memory_store().recall_for_prompt(
                    state.get("user_request", "")
                )
                block = block or ""
                mem_span.set(recalled=len(recalled))
                if recalled:
                    await _emit(state, "memory", {
                        "run_id": state.get("run_id", ""),
                        "count": len(recalled),
                        "items": [
                            {"kind": item["kind"], "text": item["text"],
                             "score": item.get("score")}
                            for item in recalled
                        ],
                    })
            else:
                mem_span.set(status="skipped", reason="AGENT_MEMORY=0")
        except Exception as exc:
            logger.debug("Memory recall skipped: %s", exc)
            mem_span.set(status="skipped", error=exc)

    return {"_memories": block, "_recalled_memories": recalled}


async def _publish_plan(state, tasks, dropped):
    """Emit a fresh snapshot whenever an accepted batch changes the plan."""
    steps = dag.display_steps(tasks)
    labels = state.get("_agent_labels") or {}

    def describe(t):
        return {"id": t["id"], "agent": t["agent"], "depends_on": t["depends_on"],
                "label": labels.get(t["agent"], t["agent"]), "prompt": (t.get("prompt") or "")[:120]}

    await _emit(state, "plan", {
        "run_id": state.get("run_id", ""), "tasks": [describe(t) for t in tasks],
        "count": len(tasks), "dropped": dropped,
        "steps": [{**describe(s), "step": s["step"], "reason": s["reason"]} for s in steps],
    })
    return steps


async def plan_node(state: dict) -> dict:
    """Supervisor planning + plan validation + agent screening."""
    reviewer = _reviewer_for(state)
    run_id = state.get("run_id", "")

    chain = _chain()
    from backend.observability import KIND_PLAN

    with chain.span(KIND_PLAN, "supervisor 规划", parent_id=_root(state)) as plan_span:
        sup_result = await orch.supervisor_node(dict(state))
        plan_span.set(
            steps=len(sup_result.get("tasks") or []),
            direct=bool(sup_result.get("final_response")),
        )
    merged = orch.merge_worker_results(dict(state), [sup_result])

    if merged.get("final_response"):
        text = merged["final_response"]
        await _emit(state, "phase", {"phase": "done", "message": "direct reply"})
        await _emit(state, "final", {
            "response": text,
            "run_id": run_id,
            "safety": reviewer.summary(),
        })
        await _emit(state, "done", {})
        # The graph published its own terminal frames. Callers that would also
        # emit them (the Celery worker) must skip, or the client sees the
        # answer twice.
        return {
            "final_response": text,
            "_terminal_emitted": True,
            **_budget_field(state),
        }

    try:
        tasks = dag.normalize(merged.get("tasks") or [])
        tasks = dag.normalize(orch.validate_and_complete_plan(tasks, state.get("user_request", "")))
        tasks, dropped = reviewer.screen_tasks(tasks)
        tasks = dag.resolve(tasks, orch._agent_deps)
    except dag.PlanError as exc:
        reason = f"执行计划无效，{exc}"
        await _emit(state, "plan_error", {"run_id": run_id, "reason": reason})
        return {"tasks": [], "final_response": reason, "_stopped_reason": reason}

    plan_steps = await _publish_plan(state, tasks, dropped)

    if not tasks:
        return {
            "tasks": [],
            "dropped_tasks": dropped,
            "final_response": (
                "计划中的步骤都引用了当前未注册的代理，无法执行。请检查技能是否已启用。"
            ),
            "_stopped_reason": "计划中没有可执行的步骤（代理未注册）",
            **_budget_field(state),
        }

    from backend.agents.policy_observer import observe_runtime, record_observation
    observation = await observe_runtime(tasks, reviewer.budget)
    record_observation(run_id, observation)

    return {
        "tasks": tasks,
        "plan_steps": plan_steps,
        "_task_status": {t["id"]: "waiting" for t in tasks},
        "dropped_tasks": dropped,
        "_policy_observation": observation,
        **_budget_field(state),
    }


async def review_plan_node(state: dict) -> dict:
    """Safety checkpoint 1 — plan review (with optional human approval)."""
    reviewer = _reviewer_for(state)
    run_id = state.get("run_id", "")
    tasks = _tasks(state)
    if not tasks:
        return {}

    await _emit(state, "phase", {"phase": "review", "message": "执行审查中..."})

    chain = _chain()
    from backend.observability import KIND_REVIEW

    with chain.span(KIND_REVIEW, "计划审查", parent_id=_root(state)) as review_span:
        decision = reviewer.review_plan(state.get("user_request", ""), tasks)
        decision = await reviewer.enrich_plan_review(
            state.get("user_request", ""), tasks, decision
        )
        review_span.set(decision=decision.decision, risk=decision.risk,
                        findings=len(decision.findings))
    reviewer.record_decision(decision, target="plan")
    await _emit(state, "safety_review", {
        "run_id": run_id, "gate": "plan", **decision.to_dict(),
    })

    if decision.blocked:
        return _refusal(state, decision)

    if decision.requires_approval:
        approval_id = uuid.uuid4().hex
        answer = interrupt({
            "run_id": run_id,
            "approval_id": approval_id,
            "gate": "plan",
            "risk": decision.risk,
            "summary": decision.summary,
            "reasons": decision.reasons[:5],
            "tasks": [t.get("agent", "") for t in tasks],
        })
        approved = _answer_approved(answer)
        await _emit(state, "approval_resolved", {
            "run_id": run_id,
            "approval_id": answer.get("approval_id", approval_id) if isinstance(answer, dict) else approval_id,
            "status": "approved" if approved else "rejected",
            "decided_by": (answer or {}).get("decided_by", "human")
            if isinstance(answer, dict) else "human",
        })
        if not approved:
            return _refusal(state, decision, "审批未通过（human）")

    return {**_budget_field(state)}


async def gate_node(state: dict) -> dict:
    """Interrupt only after the executor has drained and checkpointed live jobs."""
    pending = state.get("_pending_approval")
    if pending:
        answer = interrupt(pending)
        approved = _answer_approved(answer)
        await _emit(state, "approval_resolved", {
            "run_id": state.get("run_id", ""), "approval_id": pending["approval_id"],
            "status": "approved" if approved else "rejected",
            "decided_by": answer.get("decided_by", "human") if isinstance(answer, dict) else "human",
        })
        return {"_decisions": {**state.get("_decisions", {}), pending["task_id"]: approved},
                "_pending_approval": {}, "_gate_stage": "run", **_budget_field(state)}

    statuses = state.get("_task_status", {})
    done = all(statuses.get(t["id"]) in dag.TERMINAL for t in _tasks(state))
    return {"_gate_stage": "done" if done else "run", **_budget_field(state)}


def _primary_model(state, agent):
    key = {"image_gen": "image_model_id", "video_gen": "video_model_id"}.get(agent, "chat_model_id")
    return state.get(key) or key


async def _run_one_task(state: dict, task: dict, worker_fn: Callable) -> dict:
    """Execute a single task with the retry policy from the original loop."""
    from backend.agents import recovery
    from backend.observability import set_current_agent

    agent = task.get("agent", "")
    set_current_agent(agent)

    reviewer = _reviewer_for(state)
    chain = _chain()
    from backend.observability import KIND_ATTEMPT, KIND_TASK

    attempts = 0
    output: dict = {}
    current = task
    started = time.monotonic()
    session = new_session(current_context(), worker_fn, reviewer)

    task_span = chain.start(
        KIND_TASK, agent, agent=agent, parent_id=_root(state),
        task_id=task.get("id", ""),
        prompt=(task.get("prompt") or "")[:100],
    )

    while True:
        attempts += 1
        attempt_span = chain.start(
            KIND_ATTEMPT, f"第 {attempts} 次尝试", agent=agent,
            parent_id=task_span.span_id,
        )
        try:
            ctx = current_context()
            if ctx:
                ctx.span_id = attempt_span.span_id
            timeout = orch._task_timeout_seconds(agent)
            inputs = orch._state_for_task(dict(state), current)
            call = session.run(inputs, worker_fn) if session else worker_fn(inputs)
            with model_scope(reviewer, task["id"]):
                output = await asyncio.wait_for(call, timeout=timeout)
        except ModelLimit as exc:
            if session:
                session.stop, session.issue = "budget", str(exc)
            output = {f"{agent}_results": [{"error": str(exc)}]}
            chain.finish(attempt_span, status="failed", error=str(exc))
            break
        except asyncio.CancelledError:
            chain.finish(attempt_span, status="cancelled")
            chain.finish(task_span, status="cancelled", attempts=attempts)
            raise
        except asyncio.TimeoutError:
            logger.error("Agent Loop: '%s' timed out", task.get("id"))
            output = {f"{agent}_results": [{"error": "task timed out"}]}
        except Exception as exc:
            logger.error("Agent Loop: '%s' error: %s", task.get("id"), exc)
            output = {f"{agent}_results": [{"error": str(exc)}]}

        if not isinstance(output, dict):
            output = {f"{agent}_results": [{"error": "worker returned a non-dict result"}]}

        usable = not recovery.is_unusable(output)
        if usable:
            chain.finish(attempt_span, ok=True)
            break

        reason = recovery.failure_reason(output)
        if any(token in reason.lower() for token in ("429", "rate limit", "timeout", "timed out")):
            reviewer.budget.throttle(_primary_model(state, agent))
        chain.finish(attempt_span, status="failed", error=reason)

        if session and session.issue:
            break  # supervisor handles unresolved cooperation, not blind worker retries
        if attempts >= recovery.max_attempts():
            break
        if not reviewer.budget.allow_retry():
            break

        transient = recovery.classify_failure(reason) == recovery.TRANSIENT
        reviewer.budget.consume_retry()
        task_span.set(status="retried", attempts=attempts)
        delay = recovery.backoff_seconds(attempts) if transient else 0.0
        await _emit(state, "agent_retry", {
            "run_id": state.get("run_id", ""),
            "agent": agent,
            "task_id": task.get("id", ""),
            "label": _label(agent, state),
            "attempt": attempts + 1,
            "max_attempts": recovery.max_attempts(),
            "kind": recovery.TRANSIENT if transient else recovery.SEMANTIC,
            "reason": reason,
            "backoff_seconds": round(delay, 1),
        })
        reviewer.record(
            "agent.retry", stage="wave", target=task.get("id", ""),
            decision="allow", risk="medium" if not transient else "low",
            severity="warning",
            message=f"{agent} 第 {attempts + 1} 次尝试：{reason}",
            details={"kind": "transient" if transient else "semantic", "delay": delay},
        )
        if delay:
            await asyncio.sleep(delay)
        current = recovery.retry_task(task, attempts, reason, transient=transient)

    if recovery.is_unusable(output):
        chain.finish(task_span, status="failed",
                     error=recovery.failure_reason(output), attempts=attempts)
    elif attempts > 1:
        # Succeeded, but only after a retry — say so in the chain.
        chain.finish(task_span, status="retried", attempts=attempts)
    else:
        chain.finish(task_span, attempts=attempts)

    return {
        "task": task,
        "output": output,
        "attempts": attempts,
        "duration": time.monotonic() - started,
        "unusable": recovery.is_unusable(output),
        "collaboration": session.record() if session and session.stop else None,
    }


def _local_enabled():
    return os.getenv("AGENT_LOCAL_A2A", "1").lower() not in ("0", "false", "off")


async def _dispatch_task(state, task, workers, reviewer):
    """Keep a branch-scoped snapshot and bus alive until the worker finishes."""
    agent = task["agent"]
    inputs = orch._state_for_task(state, task)
    if not _local_enabled():
        return await _run_one_task(inputs, task, workers[agent])
    async with wave_bus(state, workers, reviewer, inputs=inputs) as bus:
        with bus.bind(agent, task["id"]):
            return await _run_one_task(inputs, task, workers[agent])


async def _commit_task(state, item, reviewer, queue):
    """Review a completed result before making any of its children runnable."""
    task, output = item["task"], item["output"]
    tid, agent = task["id"], task["agent"]
    if item.get("collaboration"):
        record = item["collaboration"]
        state["_collaboration"][tid] = record
        reviewer.record("a2a.collaboration", stage="action", target=tid,
                        message=record["stop"], details=record)
    decision = reviewer.review_output(task, output)
    reviewer.record_decision(decision, target=tid)
    if decision.findings or decision.decision != "allow":
        await _emit(state, "safety_review", {
            "run_id": state.get("run_id", ""), "gate": "output", **decision.to_dict(),
        })
    output, _ = reviewer.scrub_output(output)
    status = "failed" if item["unusable"] else "succeeded"
    if item["unusable"] and output == {f"{agent}_results": []}:
        status = "empty"
    if not decision.allowed:
        state["safety_blocks"].append(orch._block_record(task, decision, "output"))
        status = "blocked"
        output = {}

    additions = output.get("_add_tasks")
    if additions and status == "succeeded":
        try:
            if not isinstance(additions, list):
                raise dag.PlanError(f"{tid} 的 _add_tasks 必须为列表")
            size = len(state["tasks"])
            extended = orch.extend_plan(state["tasks"], additions)
            state["tasks"] = extended
            queue.extend(extended[size:])
            await _publish_plan(state, extended, state.get("dropped_tasks", []))
        except dag.PlanError as exc:
            status = "failed"
            state["_stopped_reason"] = str(exc)
            await _emit(state, "plan_error", {"task_id": tid, "reason": str(exc)})

    # Only result channels may cross the worker boundary. Keep the old flat
    # fields for synthesis and a per-task index for dispatching exact inputs.
    results = {k: v for k, v in output.items() if k.endswith("_results") or k == "skill_outputs"}
    if "messages" in output:
        orch.merge_worker_results(state, [{"messages": output["messages"]}])
    orch.merge_worker_results(state, [results])
    state["_task_outputs"][tid] = results
    accumulated = state["_accumulated"]
    collected_html = state["_collected_html"]
    for key in orch.RESULT_KEYS:
        if key in output and output[key]:
            value = output[key]
            if key == "skill_outputs" and isinstance(value, dict):
                target = accumulated.setdefault(key, {})
                for sk_name, items in value.items():
                    target.setdefault(sk_name, []).extend(items or [])
                from backend.api import _HTML_DETECT_RE, save_skill_html
                for sk_name, items in value.items():
                    for entry in (items or []):
                        if not isinstance(entry, dict):
                            continue
                        if entry.get("html_url"):
                            collected_html.append({
                                "skill_name": sk_name,
                                "html_url": entry["html_url"],
                                "title": entry.get("html_title", ""),
                                "task": entry.get("task", ""),
                            })
                            continue
                        text = entry.get("result", "")
                        if isinstance(text, str) and _HTML_DETECT_RE.search(text[:500]):
                            saved = save_skill_html(
                                sk_name, text, title=entry.get("task", "")
                            )
                            entry["html_url"] = saved["html_url"]
                            entry["html_title"] = saved["title"]
                            collected_html.append({
                                "skill_name": sk_name,
                                "html_url": entry["html_url"],
                                "title": entry.get("html_title", ""),
                                "task": entry.get("task", ""),
                            })
            else:
                accumulated.setdefault(key, []).extend(
                    value if isinstance(value, list) else [value]
                )

    summary = orch._summarize_output(agent, output)
    if status != "succeeded":
        summary["summary"] = {"failed": "任务失败", "empty": "未找到可用数据",
                              "blocked": "产物未通过审查"}.get(status, status)
        if status == "failed" and item.get("collaboration", None):
            summary["summary"] = item["collaboration"]["issue"] or summary["summary"]

    try:
        from backend.observability import TaskRecord, current_trace

        trace = current_trace()
        if trace is not None:
            trace.add_task(TaskRecord(
                agent=agent,
                task_id=task.get("id", ""),
                attempts=item["attempts"],
                duration=item["duration"],
                status="done" if status == "succeeded" else status,
                result_key=summary.get("result_key", ""),
                count=summary.get("count", 0),
            ))
    except Exception as exc:
        logger.debug("Task trace skipped: %s", exc)

    done_data = {
        "agent": task.get("id") or task.get("agent", ""),
        "agent_type": agent,
        "label": _label(agent, state),
        "task_id": task.get("id", ""),
        "slide_index": task.get("slide_index"),
        "status": "done" if status == "succeeded" else status,
        "attempts": item["attempts"],
        "duration": round(item["duration"], 2),
        **summary,
    }
    if decision is not None and decision.findings:
        done_data["review"] = {"risk": decision.risk, "summary": decision.summary}
    await _emit(state, "agent_done", done_data)

    queue.finish(tid, status)
    if status == "succeeded":
        state["_completed"].append(tid)


async def _skip_task(state, queue, task, status, reason):
    tid = task["id"]
    queue.finish(tid, status)
    await _emit(state, "agent_done", {
        "agent": tid, "task_id": tid, "agent_type": task["agent"],
        "label": _label(task["agent"], state), "status": status,
        "summary": reason, "result_key": "", "count": 0,
    })


async def _authorize(state, reviewer, task):
    """Return None when an approval needs a checkpoint before dispatch."""
    tid = task["id"]
    if tid in state["_decisions"]:
        return state["_decisions"][tid]
    decision = reviewer.review_action(task)
    reviewer.record_decision(decision, target=tid)
    if not decision.allowed:
        await _emit(state, "safety_review", {
            "run_id": state.get("run_id", ""), "gate": "action", **decision.to_dict(),
        })
    if decision.requires_approval:
        state["_pending_approval"] = {
            "run_id": state.get("run_id", ""), "approval_id": uuid.uuid4().hex,
            "gate": "action", "risk": decision.risk, "summary": decision.summary,
            "reasons": decision.reasons[:5], "task": task.get("prompt", "")[:180],
            "agent": task["agent"], "task_id": tid,
        }
        return None
    if decision.blocked:
        state["safety_blocks"].append(orch._block_record(task, decision, "action", "被安全策略拦截"))
    state["_decisions"][tid] = decision.allowed
    return decision.allowed


async def execute_node(state: dict) -> dict:
    """Schedule ready tasks, committing each result before releasing its dependants."""
    from copy import deepcopy

    reviewer = _reviewer_for(state)
    budget = reviewer.budget
    workers = orch._get_worker_registry()
    tasks = _tasks(state)
    completed = _completed_ids(state)
    statuses = dict(state.get("_task_status") or {tid: "succeeded" for tid in completed})
    depths = dict(state.get("_task_depths") or {})
    queue = dag.ReadyQueue(tasks, statuses, depths, state.get("_depth_base", 0))
    live = {
        **state, "tasks": tasks, "_task_status": statuses, "_task_depths": depths,
        "_completed": sorted(completed), "_task_outputs": dict(state.get("_task_outputs") or {}),
        "_collaboration": dict(state.get("_collaboration") or {}),
        "_decisions": dict(state.get("_decisions") or {}),
        "safety_blocks": list(state.get("safety_blocks") or []),
        "_accumulated": deepcopy(state.get("_accumulated") or {}),
        "_collected_html": list(state.get("_collected_html") or []),
    }
    running = {}
    queued_at = {}
    active = Counter()
    awaiting_approval = False
    local = _local_enabled()
    try:
        while running or (queue.ready and not awaiting_approval):
            ready = [] if awaiting_approval else list(queue.ready.items())
            for tid, task in ready:
                queued_at.setdefault(tid, time.monotonic())
                can_supplement = local and workers.get(task["agent"]) in (analyst_worker, chart_worker)
                bad = queue.failed_inputs(task, can_supplement)
                if bad or task["agent"] not in workers:
                    reason = f"依赖任务未成功 {', '.join(bad)}" if bad else "Agent 不可用"
                    await _skip_task(live, queue, task, "blocked", reason)
                    continue
                model = _primary_model(live, task["agent"])
                if len(running) >= budget.max_concurrency or active[model] >= budget.model_limit(model):
                    continue
                if depths[tid] > budget.max_waves or not budget.allow_steps():
                    reason = orch._budget_note(reviewer)
                    live["_stopped_reason"] = reason
                    await _emit(live, "budget_exceeded", {
                        "run_id": live.get("run_id", ""), "reason": reason, "budget": budget.snapshot(),
                    })
                    await _skip_task(live, queue, task, "cancelled", reason)
                    continue
                allowed = await _authorize(live, reviewer, task)
                if allowed is None:
                    # Never call interrupt from the executor: resuming it would replay jobs.
                    awaiting_approval = True
                    break
                if not allowed:
                    blocked = any(b.get("task_id") == tid for b in live["safety_blocks"])
                    if not blocked:
                        live["safety_blocks"].append({
                            "task_id": tid, "agent": task["agent"], "stage": "action",
                            "risk": "high", "summary": "审批未通过", "reasons": ["human rejected"],
                        })
                    await _skip_task(live, queue, task, "blocked" if blocked else "rejected", "审批未通过")
                    continue

                queue.ready.pop(tid)
                statuses[tid] = "running"
                budget.waves = max(budget.waves, depths[tid])
                budget.consume_steps()
                delay = time.monotonic() - queued_at.pop(tid)
                budget.queue_seconds += delay
                await _emit(live, "agent_start", {
                    "agent": tid, "agent_type": task["agent"], "task_id": tid,
                    "label": _label(task["agent"], live), "task": task.get("prompt", "")[:180],
                    "task_count": 1, "slide_index": task.get("slide_index"),
                    "queue_seconds": round(delay, 4), "depends_on": task["depends_on"],
                })
                job = asyncio.create_task(_dispatch_task(live, task, workers, reviewer))
                running[job] = (task, model)
                active[model] += 1
                budget.peak_concurrency = max(budget.peak_concurrency, len(running))
                budget.peak_by_model[model] = max(budget.peak_by_model.get(model, 0), active[model])

            if not running:
                continue
            done, _ = await asyncio.wait(running, timeout=30, return_when=asyncio.FIRST_COMPLETED)
            if not done:
                await _emit(live, "heartbeat", {})
            for job in done:
                task, model = running.pop(job)
                active[model] -= 1
                if job.cancelled():
                    await _skip_task(live, queue, task, "cancelled", "任务已取消")
                    continue
                item = job.result()
                await _commit_task(live, item, reviewer, queue)
                if statuses[task["id"]] == "succeeded" and item["attempts"] == 1:
                    budget.recover_capacity(model)
    finally:
        for job in running:
            job.cancel()
        if running:
            await asyncio.gather(*running, return_exceptions=True)
            for task, _ in running.values():
                await _skip_task(live, queue, task, "cancelled", "运行已取消")

    result = {k: v for k, v in live.items() if k.endswith("_results") or k in {
        "tasks", "messages", "skill_outputs", "_completed", "_task_status", "_task_outputs", "_collaboration",
        "_task_depths", "_decisions", "_pending_approval", "_stopped_reason",
        "_accumulated", "_collected_html", "safety_blocks",
    }}
    result["plan_steps"] = dag.display_steps(live["tasks"])
    return {**result, **_budget_field(state)}


async def verify_node(state: dict) -> dict:
    """Safety checkpoint 4 — goal completion confirmation."""
    reviewer = _reviewer_for(state)
    await _emit(state, "phase", {"phase": "verify", "message": "确认目标完成情况..."})

    tasks = _tasks(state)
    chain = _chain()
    from backend.observability import KIND_VERIFY

    with chain.span(KIND_VERIFY, "目标完成确认", parent_id=_root(state)) as verify_span:
        verdict = await reviewer.verify(
            state.get("user_request", ""), tasks, dict(state)
        )
        verify_span.set(
            status={"complete": "ok", "partial": "retried",
                    "incomplete": "retried", "failed": "failed"}.get(
                        verdict.get("status", ""), "ok"),
            verdict=verdict.get("status", ""),
            score=verdict.get("score"),
            unmet=len(verdict.get("unmet") or []),
        )
    reviewer.verdict = verdict
    await _emit(state, "verification", verdict)
    return {"_verification": verdict, **_budget_field(state)}


async def remediate_node(state: dict) -> dict:
    """Propose recovery steps for an incomplete run."""
    reviewer = _reviewer_for(state)
    run_id = state.get("run_id", "")
    tasks = _tasks(state)
    verdict = state.get("_verification") or {}

    if not reviewer.budget.allow_replan():
        return {"_needs_remediation": False, **_budget_field(state)}

    remediation, strategy, reason = await orch._propose_recovery(
        state.get("user_request", ""), tasks, dict(state), verdict, reviewer
    )
    if not remediation:
        return {"_needs_remediation": False, **_budget_field(state)}

    reviewer.budget.consume_replan()
    try:
        extended = orch.extend_plan(tasks, remediation)
    except dag.PlanError as exc:
        reason = f"补救计划无效，{exc}"
        await _emit(state, "plan_error", {"run_id": run_id, "reason": reason})
        return {"_needs_remediation": False, "_stopped_reason": reason, **_budget_field(state)}
    chain = _chain()
    from backend.observability import KIND_REMEDIATE

    chain.add(
        KIND_REMEDIATE, "补救回合", parent_id=_root(state),
        status="retried", strategy=strategy, reason=reason,
        round=reviewer.budget.replans,
        agents=",".join(t.get("agent", "") for t in remediation),
    )
    reviewer.record(
        "verification.remediation", stage="verify", decision="allow", risk="medium",
        severity="warning",
        message=f"追加 {len(remediation)} 个补救步骤（{strategy}，第 {reviewer.budget.replans} 轮）",
        details={"strategy": strategy, "reason": reason,
                 "tasks": [t.get("agent") for t in remediation]},
    )
    await _emit(state, "remediation", {
        "run_id": run_id,
        "round": reviewer.budget.replans,
        "strategy": strategy,
        "reason": reason,
        "tasks": [
            {"agent": t.get("agent", ""),
             "prompt": (t.get("prompt") or "")[:120]}
            for t in remediation
        ],
    })

    steps = await _publish_plan(state, extended, state.get("dropped_tasks", []))
    return {
        "tasks": extended,
        "_depth_base": reviewer.budget.waves,
        "plan_steps": steps,
        "_task_status": {**state.get("_task_status", {}),
                         **{t["id"]: "waiting" for t in extended[len(tasks):]}},
        "_needs_remediation": True,
        **_budget_field(state),
    }


# ── routing ────────────────────────────────────────────────────────────


def route_after_plan(state: dict) -> str:
    if state.get("final_response"):
        return "end"
    if state.get("_refused"):
        return "end"
    if not (state.get("tasks") or []):
        return "end"
    return "review"


def route_after_review(state: dict) -> str:
    if state.get("_refused") or state.get("final_response"):
        return "end"
    return "gate"


def route_gate(state: dict) -> str:
    stage = state.get("_gate_stage") or "run"
    if stage == "pending":
        return "gate"
    if stage == "done":
        return "verify"
    return "execute"


def route_remediate(state: dict) -> str:
    if state.get("_needs_remediation"):
        return "gate"
    return "end"


# ── graph assembly ─────────────────────────────────────────────────────


def _state_schema():
    """Build the graph schema, including dynamically declared result channels.

    A custom skill owns its ``result_key`` (e.g. ``flaky_results``).  LangGraph
    drops any state key that is not a declared channel, so those keys have to be
    discovered from the registry at build time rather than hard-coded here.
    """
    annotations = dict(AgentState.__annotations__)
    try:
        from backend.skills.registry import skill_registry

        for skill in skill_registry.get_enabled().values():
            key = getattr(skill, "result_key", "") or ""
            if key and key not in annotations:
                # Match the string-annotation style of ``AgentState`` (this
                # module uses ``from __future__ import annotations``).
                annotations[key] = "list"
    except Exception as exc:  # registry unavailable — built-ins still work
        logger.debug("Dynamic state channels skipped: %s", exc)
    return TypedDict("GraphAgentState", annotations, total=False)  # type: ignore[misc]


def build_graph():
    """Build and return the uncompiled graph."""
    graph = StateGraph(_state_schema())

    graph.add_node("memory", memory_node)
    graph.add_node("plan", plan_node)
    graph.add_node("review_plan", review_plan_node)
    graph.add_node("gate", gate_node)
    graph.add_node("execute", execute_node)
    graph.add_node("verify", verify_node)
    graph.add_node("remediate", remediate_node)

    graph.add_edge(START, "memory")
    graph.add_edge("memory", "plan")

    graph.add_conditional_edges("plan", route_after_plan, {
        "review": "review_plan",
        "end": END,
    })
    graph.add_conditional_edges("review_plan", route_after_review, {
        "gate": "gate",
        "end": END,
    })
    graph.add_conditional_edges("gate", route_gate, {
        "gate": "gate",
        "execute": "execute",
        "verify": "verify",
    })
    graph.add_edge("execute", "gate")
    # verify always hands over to remediate; that node decides whether a
    # recovery round is warranted (it owns the budget and the gap analysis).
    graph.add_edge("verify", "remediate")
    graph.add_conditional_edges("remediate", route_remediate, {
        "gate": "gate",
        "end": END,
    })

    return graph


def recursion_limit() -> int:
    """Graph recursion guard; generous because gate/execute ping-pong."""
    raw = os.environ.get("AGENT_GRAPH_RECURSION_LIMIT", "200")
    try:
        return max(25, int(raw))
    except (TypeError, ValueError):
        return 200


def compile_graph(cp=None):
    """Compile the graph with an optional checkpointer."""
    return build_graph().compile(checkpointer=cp)
