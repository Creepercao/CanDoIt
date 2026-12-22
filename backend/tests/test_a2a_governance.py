"""Offline regression cases for run-level A2A governance and replay protection."""
import asyncio
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from backend.agents import graph_flow, orchestrator, runner
from backend.agents.a2a import LocalCallError, Message, Task, current_context
from backend.agents.a2a.runtime import wave_bus
from backend.agents.run_claim import RunClaim
from backend.safety import SafetyReviewer, get_audit_log
from backend.safety.meter import ModelLimit, invoke_model, model_scope


@pytest.fixture
def run(safety_env, fake_skills, monkeypatch):
    for name in ("AGENT_A2A_ROUTES", "AGENT_A2A_MAX_DEPTH", "AGENT_MAX_TOKENS",
                 "AGENT_MAX_COST_USD", "AGENT_MODEL_PRICING"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AGENT_LOCAL_A2A", "1")
    monkeypatch.setenv("AGENT_MEMORY", "0")
    monkeypatch.setenv("AGENT_MAX_REPLANS", "0")
    state = orchestrator.make_initial_state(user_request="sensitive user text", chat_model_id="demo")
    state["messages"] = ["private"]
    reviewer = SafetyReviewer(state["run_id"], model_id="demo")
    yield state, reviewer
    graph_flow.release_reviewer(state["run_id"])


def message(state):
    return Message(state["run_id"], "analyst", "research", "analysis", Task("sales"), "ask")


def outcomes(state):
    return [e["details"]["outcome"] for e in get_audit_log().query(
        run_id=state["run_id"], event="a2a.delivery")]


def test_explicit_request_id_crosses_bus_instances_and_rejects_conflicts(run):
    state, reviewer = run
    workers = orchestrator._get_worker_registry()

    async def ask(prompt):
        async with wave_bus(state, workers, reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                return await ctx.ask("research", prompt, request_id="sales-2023")

    async def scenario():
        first = await ask("sales")
        assert first == await ask("sales")
        with pytest.raises(LocalCallError, match="Conflicting"):
            await ask("cost")

    asyncio.run(scenario())
    assert reviewer.budget.steps == 1


def test_timeout_cancels_last_waiter_and_cannot_repeat_side_effect(run):
    state, reviewer = run
    calls = []
    stopped = asyncio.Event()

    async def research(_):
        calls.append(1)
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def scenario():
        async with wave_bus(state, {"research": research}, reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                with pytest.raises(asyncio.TimeoutError):
                    await ctx.ask("research", "go", request_id="once", timeout=0.1)
                await asyncio.wait_for(stopped.wait(), 1)
                with pytest.raises(LocalCallError, match="Cancelled"):
                    await ctx.ask("research", "go", request_id="once")
        assert not bus.guard.edges

    asyncio.run(scenario())
    assert calls == [1] and "timeout" in outcomes(state)


def test_same_delivery_joins_one_worker_and_reuses_reviewed_copy(run):
    state, reviewer = run
    msg = message(state)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def research(child):
        calls.append(child)
        entered.set()
        await release.wait()
        return {"research_results": [{"synthesis": "ok"}]}

    async def scenario():
        async with wave_bus(state, {"research": research}, reviewer) as bus:
            first = asyncio.create_task(bus.request(msg, ("analyst",)))
            await asyncio.wait_for(entered.wait(), 1)
            other = asyncio.create_task(bus.request(msg, ("analyst",)))
            await asyncio.sleep(0)
            first.cancel()
            with pytest.raises(asyncio.CancelledError):
                await first
            release.set()
            reply = await other
            reply.artifact.data.clear()
            replay = await bus.request(msg, ("analyst",))
            assert replay.message_id == reply.message_id and replay.artifact.data
            with pytest.raises(LocalCallError, match="Conflicting"):
                await bus.request(replace(msg, task=Task("different")), ("analyst",))
            assert not bus.guard.edges

    asyncio.run(scenario())
    assert len(calls) == reviewer.budget.steps == 1
    assert calls[0]["messages"] == [] and calls[0]["user_request"] == "sales"
    assert "private" not in str(calls[0])
    assert outcomes(state).count("duplicate") == 2 and "conflict" in outcomes(state)


def test_two_branch_wait_cycle_is_rejected_and_edges_are_released(run):
    state, reviewer = run
    entered, release = asyncio.Event(), asyncio.Event()

    async def research(_):
        entered.set()
        await release.wait()
        return {"research_results": []}

    async def analyst(_):
        return {"analyst_results": []}

    async def scenario():
        workers = {"research": research, "analyst": analyst}
        async with wave_bus(state, workers, reviewer) as one, wave_bus(state, workers, reviewer) as two:
            with one.bind("analyst", "a") as ctx:
                call = asyncio.create_task(ctx.ask("research", "go"))
                await asyncio.wait_for(entered.wait(), 1)
            with two.bind("research", "r") as ctx:
                with pytest.raises(LocalCallError, match="Circular"):
                    await ctx.ask("analyst", "back")
                release.set()
                await call
                await ctx.ask("analyst", "after")
            assert not one.guard.edges

    asyncio.run(scenario())
    assert reviewer.budget.steps == 2 and "cycle" in outcomes(state)


@pytest.mark.parametrize("target,data", [
    ("code", {}), ("ppt_slide", {}), ("research", {"messages": ["private"]}),
    ("research", {"collaboration": "yes"}), ("research", {"evidence": "forbidden"}),
])
def test_restricted_agents_and_fields(run, target, data):
    state, reviewer = run

    async def scenario():
        workers = orchestrator._get_worker_registry()
        async with wave_bus(state, workers, reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                assert [c.name for c in ctx.discover()] == ["research"]
                with pytest.raises(LocalCallError):
                    await ctx.ask(target, "check", data=data)
    asyncio.run(scenario())
    assert reviewer.budget.steps == 0


@pytest.mark.parametrize("routes", ['{"analyst":["code"]}', '{}', 'not-json'])
def test_routes_can_only_be_narrowed(run, monkeypatch, routes):
    state, reviewer = run
    monkeypatch.setenv("AGENT_A2A_ROUTES", routes)

    async def scenario():
        async with wave_bus(state, orchestrator._get_worker_registry(), reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                assert ctx.discover() == []
                with pytest.raises(LocalCallError, match="blocked"):
                    await ctx.ask("research", "check")
    asyncio.run(scenario())
    assert outcomes(state) == ["blocked"]


def test_depth_and_unexpected_response(run, monkeypatch):
    state, reviewer = run
    monkeypatch.setenv("AGENT_A2A_MAX_DEPTH", "1")

    async def analyst(_):
        with pytest.raises(LocalCallError, match="depth"):
            await current_context().ask("research", "nested")
        return {"analyst_results": [], "_add_tasks": [{"agent": "code"}]}

    async def scenario():
        workers = {**orchestrator._get_worker_registry(), "analyst": analyst}
        async with wave_bus(state, workers, reviewer) as bus:
            with bus.bind("chart", "chart") as ctx:
                with pytest.raises(LocalCallError, match="response channel"):
                    await ctx.ask("analyst", "check")
    asyncio.run(scenario())
    assert reviewer.budget.steps == 1
    assert set(outcomes(state)) == {"depth", "blocked"}


class Demo:
    model_name = "demo"
    max_tokens = 10

    def __init__(self):
        self.calls = 0

    async def ainvoke(self, messages):
        self.calls += 1
        await asyncio.sleep(0)
        return SimpleNamespace(usage_metadata={"input_tokens": 3, "output_tokens": 2})


def test_concurrent_reservations_and_checkpoint_restore(run, monkeypatch):
    state, reviewer = run
    monkeypatch.setenv("AGENT_MODEL_PRICING", '{"demo":{"input":1,"output":2}}')
    reviewer.budget.max_tokens = 60
    model = Demo()

    async def task(name):
        with model_scope(reviewer, name):
            return await invoke_model(model, [HumanMessage(content="go")])

    async def scenario():
        results = await asyncio.gather(task("a"), task("b"), return_exceptions=True)
        assert sum(isinstance(r, ModelLimit) for r in results) == 1
        await task("c")

    asyncio.run(scenario())
    budget = reviewer.budget
    assert model.calls == 2 and budget.tokens == 10 and budget.denied_calls == 1
    assert budget.cost_usd == pytest.approx(0.000014)
    assert budget.reserved_usd == budget.reserved_tokens == 0
    restored = graph_flow._reviewer_for({**state, "_budget": budget.snapshot()}).budget
    assert restored.tokens == 10 and restored.cost_usd == budget.cost_usd
    assert restored.max_tokens == 60
    assert restored.denied_calls == 1 and restored.elapsed >= budget.elapsed - 0.02


@pytest.mark.parametrize("pricing", ["", '{"other":{"input":1,"output":1}}',
                                     '{"demo":{"input":10,"output":10}}'])
def test_cost_denial_does_not_execute_peer_model(run, monkeypatch, pricing):
    state, reviewer = run
    monkeypatch.setenv("AGENT_MODEL_PRICING", pricing)
    reviewer.budget.max_cost_usd = 0.000001
    model = Demo()

    async def research(_):
        await invoke_model(model, [HumanMessage(content="go")])

    async def scenario():
        async with wave_bus(state, {"research": research}, reviewer) as bus:
            with bus.bind("analyst", "a") as ctx:
                with pytest.raises(LocalCallError) as exc:
                    await ctx.ask("research", "go")
                assert exc.value.code == "budget"
    asyncio.run(scenario())
    assert model.calls == 0 and reviewer.budget.denied_calls == 1
    assert get_audit_log().query(event="model.budget", run_id=state["run_id"])


def test_cancelled_provider_releases_reservation_and_charges_estimate(run):
    _, reviewer = run
    entered = asyncio.Event()

    async def hold(_):
        entered.set()
        await asyncio.Event().wait()

    async def scenario():
        with model_scope(reviewer, "t"):
            call = asyncio.create_task(invoke_model(SimpleNamespace(ainvoke=hold, max_tokens=10),
                                                    [HumanMessage(content="go")]))
            await asyncio.wait_for(entered.wait(), 1)
            call.cancel()
            with pytest.raises(asyncio.CancelledError):
                await call
    asyncio.run(scenario())
    assert reviewer.budget.reserved_tokens == 0
    assert reviewer.budget.estimated_calls == 1 and reviewer.budget.tokens == 44


def test_sqlite_restart_refuses_uncertain_replay(run, tmp_path, monkeypatch):
    state, _ = run
    monkeypatch.setenv("AGENT_CHECKPOINT_BACKEND", "sqlite")
    monkeypatch.setenv("AGENT_CHECKPOINT_PATH", str(tmp_path / "run.sqlite"))
    # Previous process acquired the run but never recorded completion.
    subprocess.run([sys.executable, "-c",
                    "import sys; from backend.agents.run_claim import RunClaim; "
                    "assert RunClaim(sys.argv[1]).claim() is None", state["run_id"]],
                   check=True, timeout=30)
    result = asyncio.run(runner.run_graph(state))
    assert result["_duplicate_run"] and "中断" in result["final_response"]
    assert get_audit_log().query(event="run.replay_blocked", run_id=state["run_id"])


def test_completed_run_cannot_be_dispatched_twice(run, tmp_path, monkeypatch):
    from backend.mq.worker import run_in_worker

    state, _ = run
    monkeypatch.setenv("AGENT_CHECKPOINT_BACKEND", "sqlite")
    monkeypatch.setenv("AGENT_CHECKPOINT_PATH", str(tmp_path / "run.sqlite"))
    calls = []

    async def plan(_):
        calls.append(1)
        return {"tasks": [{"id": "r", "agent": "research", "prompt": "go"}]}

    monkeypatch.setattr(orchestrator, "supervisor_node", plan)
    first = asyncio.run(runner.run_graph(state))
    assert first["_task_status"]["r"] == "succeeded"
    assert asyncio.run(run_in_worker(state))["terminal"] == "duplicate"
    assert len(calls) == 1


def test_driver_cancellation_is_durable(run, tmp_path, monkeypatch):
    state, _ = run
    monkeypatch.setenv("AGENT_CHECKPOINT_BACKEND", "sqlite")
    monkeypatch.setenv("AGENT_CHECKPOINT_PATH", str(tmp_path / "cancel.sqlite"))
    entered, stopped = asyncio.Event(), asyncio.Event()

    async def plan(_):
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            stopped.set()

    async def scenario():
        job = asyncio.create_task(runner.run_graph(state))
        await asyncio.wait_for(entered.wait(), 5)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert stopped.is_set()

    monkeypatch.setattr(orchestrator, "supervisor_node", plan)
    asyncio.run(scenario())
    assert RunClaim(state["run_id"]).claim() == "cancelled"
    assert "取消" in asyncio.run(runner.run_graph(state))["final_response"]
