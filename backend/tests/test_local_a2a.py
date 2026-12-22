"""Offline coverage for the local transport and live LangGraph worker boundary."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.agents import builtin_workers as workers, graph_flow, orchestrator
from backend.agents.a2a import AgentCard, LocalBus, LocalCallError, Task, current_context
from backend.agents.a2a.runtime import wave_bus
from backend.agents.agent_loader import load_builtin_agents
from backend.safety import SafetyReviewer


def _cards():
    return {name: AgentCard(name, name, name, name + "_results")
            for name in ("research", "analyst", "chart")}


def test_concurrent_replies_are_correlated_and_isolated():
    async def scenario(run_id):
        received = []
        ready = asyncio.Event()

        async def handle(message):
            ctx = current_context()
            assert ctx.agent == "research" and ctx.incoming is message
            assert message.parent_task_id == "analysis" and message.run_id == run_id
            received.append(message)
            if message.kind == "send":
                return
            if message.task.prompt == "first":
                await ready.wait()
            else:
                ready.set()
            await ctx.reply(message, f"{run_id}/{message.task.prompt}")

        async with LocalBus(run_id, _cards(), handle) as bus:
            with bus.bind("analyst", "analysis") as ctx:
                assert [c.name for c in ctx.discover("RESEARCH")] == ["research"]
                sent = await ctx.send("research", "notice")
                assert sent == received[0].message_id
                a, b = await asyncio.gather(
                    ctx.ask("research", "first", timeout=2),
                    ctx.delegate("research", Task("second"), timeout=2),
                )
                assert [a.reply_to, b.reply_to] == [m.message_id for m in received[1:]]
                assert a.artifact.data == {"text": run_id + "/first"}
                assert b.artifact.data == {"text": run_id + "/second"}
                assert a.sender == "research" and a.receiver == "analyst"
                assert current_context() is ctx
            assert current_context() is None
        with pytest.raises(LocalCallError, match="Inactive"):
            await ctx.ask("research", "late")

    async def both():
        await asyncio.gather(scenario("one"), scenario("two"))

    asyncio.run(both())


def test_errors_cycle_timeout_and_cleanup():
    async def scenario():
        stopped = asyncio.Event()

        async def handle(message):
            if message.task.prompt == "cycle":
                return await current_context().ask("chart", "loop")
            if message.task.prompt == "slow":
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()
            if message.task.prompt == "error":
                raise ValueError("worker failed")
            return {"ok": True}

        async with LocalBus("run", _cards(), handle) as bus:
            with bus.bind("chart", "c") as ctx:
                with pytest.raises(LocalCallError, match="Unknown"):
                    await ctx.ask("disabled", "test")
                with pytest.raises(LocalCallError, match="Circular"):
                    await ctx.ask("analyst", "cycle")
                with pytest.raises(LocalCallError, match="worker failed"):
                    await ctx.ask("analyst", "error")
                with pytest.raises(asyncio.TimeoutError):
                    await ctx.ask("analyst", "slow", timeout=0.05)
                await asyncio.wait_for(stopped.wait(), 1)
                assert (await ctx.ask("analyst", "again")).artifact.data == {"ok": True}

    asyncio.run(scenario())


def test_review_and_budget_apply_to_nested_calls(safety_env, fake_skills):
    state = orchestrator.make_initial_state()
    reviewer = SafetyReviewer(state["run_id"])
    reviewer.budget.max_steps = 1
    calls = []

    async def analyst(child):
        calls.append(child["_current_task"])
        child["messages"].append("private")
        return {"analyst_results": [{"result": "ok"}]}

    async def scenario():
        async with wave_bus(state, {"analyst": analyst}, reviewer) as bus:
            with bus.bind("research", "a") as ctx:
                with pytest.raises(LocalCallError, match="approval"):
                    await ctx.ask("analyst", "cleanup", data={"evidence": "rm -rf /"})
                assert not calls and reviewer.budget.steps == 0
                result = await ctx.delegate("analyst", {"prompt": "print hello"})
                assert result.artifact.data["analyst_results"][0]["result"] == "ok"
                assert calls[0]["sender"] == "research" and not state["messages"]
                with pytest.raises(LocalCallError, match="budget"):
                    await ctx.ask("analyst", "again")
                assert len(calls) == 1

    asyncio.run(scenario())


def test_cancelled_wave_stops_pending_peer(safety_env, fake_skills, monkeypatch):
    state = orchestrator.make_initial_state()
    state["tasks"] = [{"id": "a", "agent": "analyst", "prompt": "check"}]
    entered, stopped = asyncio.Event(), asyncio.Event()

    async def analyst(_):
        await current_context().ask("research", "check")

    async def research(_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    monkeypatch.setenv("AGENT_LOCAL_A2A", "1")
    monkeypatch.setattr(fake_skills.get("analyst"), "worker", analyst)
    monkeypatch.setattr(fake_skills.get("research"), "worker", research)

    async def scenario():
        wave = asyncio.create_task(graph_flow.execute_node(state))
        await asyncio.wait_for(entered.wait(), timeout=2)
        wave.cancel()
        with pytest.raises(asyncio.CancelledError):
            await wave
        assert stopped.is_set()

    try:
        asyncio.run(scenario())
    finally:
        graph_flow.release_reviewer(state["run_id"])


def test_blocked_agent_cannot_be_invoked_again(safety_env, fake_skills):
    state = orchestrator.make_initial_state()
    state["safety_blocks"] = [{"agent": "research"}]
    reviewer = SafetyReviewer(state["run_id"])

    async def scenario():
        async with wave_bus(state, orchestrator._get_worker_registry(), reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                with pytest.raises(LocalCallError, match="blocked"):
                    await ctx.ask("research", "retry")
                assert reviewer.budget.steps == 0

    asyncio.run(scenario())


SPEC = {"viable": True, "chart_type": "bar", "title": "Sales",
        "labels": ["2023"], "datasets": [{"label": "Units", "values": [42]}]}


@pytest.fixture
def pipeline(monkeypatch, safety_env, fake_skills):
    # Use real YAML, analyst, chart, worker dispatch and graph state merging.
    monkeypatch.setenv("AGENT_A2A_AUTONOMY", "0")  # V1 rule-based fallback contract
    for skill in load_builtin_agents():
        fake_skills.register(skill)
    monkeypatch.setenv("AGENT_LOCAL_A2A", "1")
    monkeypatch.setenv("AGENT_TASK_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("AGENT_MAX_REPLANS", "0")
    monkeypatch.setenv("AGENT_MEMORY", "0")
    seen = []

    async def extract(messages):
        seen.append(messages[0].content)
        return SimpleNamespace(content=json.dumps(SPEC))

    async def render(**kwargs):
        assert kwargs["datasets"] == SPEC["datasets"]
        return {"url": "/outputs/demo.png"}

    monkeypatch.setattr(workers, "_get_chat_llm", lambda state: SimpleNamespace(ainvoke=extract))
    monkeypatch.setattr(workers, "generate_chart", render)
    state = orchestrator.make_initial_state(user_request="分析年度销量")
    state["tasks"] = [
        {"id": agent, "agent": agent, "prompt": "统计销量"}
        for agent in ("research", "analyst", "chart")
    ]
    yield state, seen, fake_skills
    graph_flow.release_reviewer(state["run_id"])


@pytest.mark.parametrize("empty,enabled,expected_calls", [
    (True, True, 2), (False, True, 1), (True, False, 1), ("no_rows", True, 2),
])
def test_follow_up_after_research_wave(pipeline, monkeypatch, empty, enabled, expected_calls):
    state, seen, registry = pipeline
    monkeypatch.setenv("AGENT_LOCAL_A2A", str(int(enabled)))
    calls = []

    async def research(child):
        ctx = current_context()
        message = ctx.incoming if ctx else None
        calls.append(message)
        if message:
            assert message.sender == "analyst" and message.kind == "ask"
            assert child["_current_task"]["parent_task_id"] == "analyst"
        elif empty == "no_rows":
            return {"research_results": []}
        return {"research_results": [{
            "synthesis": "No data found from web search." if empty and not message else "销量为42台",
        }]}

    async def plan(_):
        return {"tasks": state["tasks"]}

    monkeypatch.setattr(orchestrator, "supervisor_node", plan)
    monkeypatch.setattr(registry.get("research"), "worker", research)

    async def scenario():
        from langgraph.checkpoint.memory import InMemorySaver

        config = {"configurable": {"thread_id": state["run_id"]}}
        graph = graph_flow.compile_graph(InMemorySaver())
        await graph.ainvoke(state, config)
        snapshot = await graph.aget_state(config)
        assert not snapshot.next and snapshot.values["_verification"]
        state.update(snapshot.values)
        json.dumps(state)  # no futures, queues or context objects in checkpoints

    asyncio.run(scenario())
    assert len(calls) == expected_calls
    assert len(state["research_results"]) == expected_calls - (empty == "no_rows")
    assert len(seen) == 1 and ("销量为42台" in seen[0]) == (enabled or not empty)
    assert state["chart_results"][0]["chart_spec"] == SPEC
    assert state["_budget"]["steps"] == 2 + expected_calls


def test_chart_delegates_missing_analysis(pipeline):
    state, seen, _ = pipeline
    state["_completed"] = ["research", "analyst"]
    state["research_results"] = [{"synthesis": "销量为42台"}]
    result = asyncio.run(graph_flow.execute_node(state))
    assert len(seen) == 1
    assert result["analyst_results"][0]["structured_data"] == SPEC
    assert result["chart_results"][0]["chart_spec"] == SPEC
    assert result["_budget"]["steps"] == 2
