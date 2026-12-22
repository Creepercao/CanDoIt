"""Bridge enabled Skill workers to the local bus for one DAG task."""
from __future__ import annotations

import asyncio
from copy import deepcopy

from backend.observability import set_current_agent
from backend.safety.meter import ModelLimit, model_scope
from backend.skills.registry import skill_registry

from .bus import LocalBus, LocalCallError
from .guard import DeliveryGuard
from .models import AgentCard, Message


def _input_text(value):
    """Preserve word and line boundaries in policy checks on structured data."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from _input_text(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _input_text(item)
    else:
        yield str(value)


def _task(message: Message) -> dict:
    return {
        "id": message.task.id, "agent": message.receiver, "prompt": message.task.prompt,
        "data": message.task.data, "parent_task_id": message.parent_task_id,
        "sender": message.sender,
    }


def wave_bus(state: dict, workers: dict, reviewer, *, inputs=None) -> LocalBus:
    from backend.agents import orchestrator as orch

    cards = {
        name: AgentCard(name, skill.display_name, skill.description, skill.result_key,
                        tuple(skill.depends_on))
        for name, skill in skill_registry.get_enabled().items() if name in workers
    }
    blocked = {b.get("agent") for b in state.get("safety_blocks", [])}
    decisions = state.get("_decisions", {})
    tasks = state.get("tasks") or []
    blocked.update(t["agent"] for t in tasks if decisions.get(t.get("id")) is False)
    done = set(state.get("_completed") or [])
    done.update(tid for tid, status in state.get("_task_status", {}).items() if status == "empty")
    if inputs is not None and "_input_task_ids" in inputs:
        done.intersection_update(inputs["_input_task_ids"])
    completed = frozenset(t["agent"] for t in tasks if t.get("id") in done and t["agent"] not in blocked)

    async def handle(message: Message) -> dict:
        agent = message.receiver
        task = _task(message)
        if agent in blocked:
            raise LocalCallError(f"Previously blocked agent: {agent}", code="blocked")
        # A nested invocation cannot suspend the outer wave for human approval.
        # Review structured input as well as the prompt before calling a worker.
        prompt = task["prompt"]
        if task["data"]:
            prompt += "\n" + "\n".join(_input_text(task["data"]))
        decision = reviewer.review_action({**task, "prompt": prompt})
        reviewer.record_decision(decision, target=task["id"])
        if not decision.allowed:
            raise LocalCallError(f"Agent request requires approval or was blocked: {agent}",
                                 code="approval" if decision.requires_approval else "blocked")
        if not reviewer.budget.allow_steps():
            raise LocalCallError("Agent step budget exhausted", code="budget")
        reviewer.budget.consume_steps()
        reviewer.record(
            "a2a.request", stage="action", target=task["id"],
            details={"sender": message.sender, "receiver": agent, "kind": message.kind,
                     "parent_task_id": message.parent_task_id, "message_id": message.message_id},
        )
        set_current_agent(agent)
        # Share only the explicit request and the input channel needed by V1 Analyst.
        # Do not copy the user's conversation, plan, approvals or other branches.
        source = inputs if inputs is not None else state
        child = {key: source[key] for key in ("run_id", "chat_model_id", "router_model_id")
                 if key in source}
        child.update(tasks=[task], _current_task=task, messages=[], user_request=task["prompt"])
        if agent == "analyst" and not task["data"].get("collaboration"):
            child["research_results"] = [
                {k: row[k] for k in ("synthesis", "raw_text", "structured_data") if k in row}
                for row in source.get("research_results", []) if isinstance(row, dict)
            ]
        # Child mutations must not leak into a sibling's state or the next checkpoint.
        try:
            with model_scope(reviewer, task["id"]):
                return await asyncio.wait_for(
                    workers[agent](deepcopy(child)), timeout=orch._task_timeout_seconds(agent),
                )
        except ModelLimit as exc:
            raise LocalCallError(str(exc), code="budget") from exc

    def review(message: Message, result: dict) -> dict:
        task = _task(message)
        decision = reviewer.review_output(task, result)
        reviewer.record_decision(decision, target=task["id"])
        if not decision.allowed:
            raise LocalCallError(f"Agent response withheld: {message.receiver}", code="blocked")
        cleaned, _ = reviewer.scrub_output(result)
        key = cards[message.receiver].result_key
        if set(cleaned) - {key, "text"}:
            raise LocalCallError("Unexpected response channel", code="blocked")
        return cleaned

    if reviewer.delivery_guard is None:
        reviewer.delivery_guard = DeliveryGuard(reviewer)
    return LocalBus(state.get("run_id", ""), cards, handle, review,
                    completed=completed, guard=reviewer.delivery_guard)
