"""Deterministic scheduling checks, no providers or external broker required."""
import asyncio
import json
from types import SimpleNamespace

import pytest

from backend.agents import graph_flow as graph, orchestrator as orch


@pytest.fixture
def pipeline(monkeypatch, safety_env, fake_skills):
    monkeypatch.setenv("AGENT_TASK_MAX_ATTEMPTS", "1")
    monkeypatch.setenv("AGENT_MAX_REPLANS", "0")
    monkeypatch.setenv("AGENT_MEMORY", "0")
    state = orch.make_initial_state(user_request="统计销量")

    def model(steps, key="plan"):
        async def invoke(_):
            return SimpleNamespace(content=json.dumps({key: steps}))

        monkeypatch.setattr(orch, "create_chat_model", lambda **kw: SimpleNamespace(ainvoke=invoke))

    def worker(agent, fn):
        monkeypatch.setattr(fake_skills.get(agent), "worker", fn)

    yield state, model, worker
    graph.release_reviewer(state["run_id"])


@pytest.mark.parametrize("inject", [False, True])
def test_real_plan_dependency_survives_insertion(pipeline, inject):
    state, model, worker = pipeline
    first = "analyst" if inject else "research"
    model([{"step": 1, "agent": first, "prompt": "start"},
           {"step": 2, "agent": "code", "prompt": "finish", "depends_on": [1]}])
    order = []

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()

        async def slow(_):
            order.append(first)
            started.set()
            await release.wait()
            return {first + "_results": [{"value": 1}]}

        async def after(_):
            order.append("code")
            return {"code_results": [{"result": "ok"}]}

        worker(first, slow)
        worker("code", after)
        run = asyncio.create_task(graph.compile_graph().ainvoke(state))
        try:
            await asyncio.wait_for(started.wait(), 3)
            assert order == [first]
        finally:
            release.set()
            result = await asyncio.wait_for(run, 3)
        assert order == [first, "code"]
        assert result["plan_steps"][-1]["depends_on"] == [2 if inject else 1]
        assert result["tasks"][-1]["depends_on"] == [first + ":1"]

    asyncio.run(scenario())


def task(name, tid, *deps):
    return {"agent": name, "id": tid, "prompt": tid, "depends_on": list(deps)}


@pytest.mark.parametrize("batch,reason", [
    ([task("code", "a", "unknown")], "unknown"),
    ([task("code", "a", 2)], "未知步骤"),
    ([task("code", "a"), task("code", "a")], "重复任务 ID"),
    ([task("code", "a", "a")], "依赖自身"),
    ([task("code", "a", "b"), task("code", "b", "a")], "a → b → a"),
    ([task("ghost", "a"), task("code", "b", "a")], "未知任务 a"),
])
def test_invalid_plan_never_dispatches(pipeline, batch, reason):
    state, model, worker = pipeline
    model(batch, key="tasks")
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert reason in result["final_response"]
    assert not result["code_results"]


def test_invalid_dynamic_batch_is_atomic(pipeline):
    state, model, worker = pipeline
    model([task("research", "parent")])

    async def expand(_):
        return {"research_results": [{"value": 1}], "_add_tasks": [
            task("code", "valid"), task("code", "b", "c"), task("code", "c", "b"),
        ]}

    worker("research", expand)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert "成环" in result["_stopped_reason"]
    assert result["_task_status"] == {"parent": "failed"}
    assert not result["code_results"]


def test_repair_has_its_own_numbering_and_checks_cycles(pipeline, monkeypatch):
    state, _, _ = pipeline
    state["tasks"] = [task("code", "old")]
    monkeypatch.setenv("AGENT_MAX_REPLANS", "2")
    batch = [task("research", "new"), task("code", "consumer", 1)]

    async def propose(*_):
        return batch, "llm_replan", ""

    monkeypatch.setattr(orch, "_propose_recovery", propose)
    result = asyncio.run(graph.remediate_node(state))
    assert result["tasks"][-1]["depends_on"] == ["new"]
    batch[0]["depends_on"] = [2]
    result = asyncio.run(graph.remediate_node(state))
    assert not result["_needs_remediation"] and "成环" in result["_stopped_reason"]


def test_failed_input_blocks_only_its_descendants(pipeline):
    state, model, worker = pipeline
    model([task("research", "r"), task("analyst", "a"), task("chart", "c"), task("code", "ok")])

    async def fail(_):
        return {"research_results": [{"error": "could not search"}]}

    worker("research", fail)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert result["_task_status"] == {"r": "failed", "a": "blocked", "c": "blocked", "ok": "succeeded"}
    assert result["_completed"] == ["ok"]
    assert not result["analyst_results"] and not result["chart_results"]


@pytest.mark.parametrize("accept", [False, True])
def test_action_resume_keeps_completed_branch(pipeline, monkeypatch, accept):
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from backend.safety.policy import PolicyDecision
    from backend.safety import SafetyReviewer

    state, model, worker = pipeline
    model([task("research", "r"), task("code", "manual"), task("code", "child", "manual")])
    original = SafetyReviewer.review_action
    calls = []

    def review(self, t):
        if t["id"] == "manual":
            return PolicyDecision("action", decision="review", risk="high")
        return original(self, t)

    async def once(s):
        calls.append(s["_current_task"]["id"])
        return {"research_results": [{"synthesis": "sample"}]}

    worker("research", once)
    monkeypatch.setattr(SafetyReviewer, "review_action", review)

    async def scenario():
        cfg = {"configurable": {"thread_id": state["run_id"]}}
        cp = InMemorySaver()
        g = graph.compile_graph(cp)
        await g.ainvoke(state, cfg)
        paused = await g.aget_state(cfg)
        assert paused.next and paused.values["_task_status"]["r"] == "succeeded"
        graph.release_reviewer(state["run_id"])
        return await graph.compile_graph(cp).ainvoke(Command(resume={"approved": accept}), cfg)

    result = asyncio.run(scenario())
    assert calls == ["r"]
    assert result["_task_status"]["manual"] == ("succeeded" if accept else "rejected")
    assert result["_task_status"]["child"] == ("succeeded" if accept else "blocked")
    assert len(result["code_results"]) == (2 if accept else 0)


def test_ready_branches_stream_and_do_not_mix_results(pipeline):
    state, model, worker = pipeline
    model([task("research", "r1"), task("research", "r2"), task("code", "slow"),
           task("analyst", "a1", "r1"), task("analyst", "a2", "r2"),
           task("chart", "c1", "a1"), task("chart", "c2", "a2")])
    finish = asyncio.Event()
    second = asyncio.Event()
    order = []

    async def work(s):
        t = s["_current_task"]
        tid = t["id"]
        if tid == "slow":
            await finish.wait()
        elif tid == "r1":
            await second.wait()
        elif tid == "c2":
            second.set()
        elif tid == "c1":
            finish.set()
        order.append(tid)
        return {t["agent"] + "_results": [{
            "id": tid, "r": [r["id"] for r in s["research_results"]],
            "a": [a["id"] for a in s["analyst_results"]],
        }]}

    for agent in ("research", "analyst", "chart", "code"):
        worker(agent, work)

    async def scenario():
        return await asyncio.wait_for(graph.compile_graph().ainvoke(state), timeout=3)

    result = asyncio.run(scenario())
    assert order == ["r2", "a2", "c2", "r1", "a1", "c1", "slow"]
    assert result["chart_results"] == [
        {"id": "c2", "r": ["r2"], "a": ["a2"]},
        {"id": "c1", "r": ["r1"], "a": ["a1"]},
    ]
    assert result["_budget"]["waves"] == 3


def test_ppt_dynamic_fan_in(pipeline, fake_skills):
    from backend.agents.agent_loader import load_builtin_agents
    state, model, _ = pipeline
    model([task("ppt_planner", "deck")])

    async def plan(_):
        return {"skill_outputs": {"ppt_planner": [{"title": "deck"}]}, "_add_tasks": [
            task("ppt_slide", "s1"), task("ppt_slide", "s2"), task("ppt_assembler", "final"),
        ]}

    async def slide(s):
        return {"skill_outputs": {"ppt_slide": [{"id": s["_current_task"]["id"]}]}}

    async def assemble(s):
        return {"skill_outputs": {"ppt_assembler": [r["id"] for r in s["skill_outputs"]["ppt_slide"]]}}

    for skill in load_builtin_agents():
        if skill.name.startswith("ppt_"):
            skill.worker = {"ppt_planner": plan, "ppt_slide": slide, "ppt_assembler": assemble}[skill.name]
            fake_skills.register(skill)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert result["skill_outputs"]["ppt_assembler"] == ["s1", "s2"]


def test_a2a_trace_links_attempt_request_and_reply(pipeline, monkeypatch):
    from backend.observability import track_run
    from backend.agents.a2a import current_context

    state, model, worker = pipeline
    model([task("chart", "chart")])
    monkeypatch.setenv("AGENT_TASK_MAX_ATTEMPTS", "2")
    monkeypatch.setenv("AGENT_LOCAL_A2A", "1")
    replies = []

    async def request(_):
        reply = await current_context().delegate("analyst", {"prompt": "sales"})
        replies.append(reply)
        return {"chart_results": [{"error": "retry"} if len(replies) == 1 else {"result": "ok"}]}

    worker("chart", request)
    with track_run(state["run_id"]) as trace:
        result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert result["_task_status"]["chart"] == "succeeded"
    spans = trace.chain.find("a2a")
    assert len(spans) == 2
    assert [s.parent_id for s in spans] == [a.span_id for a in trace.chain.find("attempt", "chart")]
    for span, reply in zip(spans, replies):
        assert span.attributes["parent_task_id"] == "chart"
        assert span.attributes["message_id"] == reply.reply_to
        assert span.attributes["reply_id"] == reply.message_id
        assert span.attributes["artifact"] == "analyst_results"
        assert span.ended_at and span.attributes["run_id"] == state["run_id"]


@pytest.mark.parametrize("run_limit,model_limit", [(2, 4), (5, 2)])
def test_concurrency_limits_and_feedback(pipeline, monkeypatch, run_limit, model_limit):
    state, model, worker = pipeline
    monkeypatch.setenv("AGENT_MAX_CONCURRENCY", str(run_limit))
    monkeypatch.setenv("AGENT_MAX_MODEL_CONCURRENCY", str(model_limit))
    model([task("code", f"task{i}") for i in range(8)])
    running = peak = 0

    async def job(s):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        if s["_current_task"]["id"] == "task7":
            return {"code_results": [{"error": "429 rate limit"}]}
        return {"code_results": [{"result": "ok"}]}

    worker("code", job)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    budget = result["_budget"]
    assert budget["peak_concurrency"] == peak == 2
    assert budget["peak_by_model"]["chat_model_id"] == 2
    assert budget["queue_seconds"] > 0
    assert budget["throttles"] == 1
    assert len(result["code_results"]) == 8


def test_cancelled_worker_releases_slot_and_does_not_unlock_children(pipeline, monkeypatch):
    state, model, worker = pipeline
    monkeypatch.setenv("AGENT_MAX_CONCURRENCY", "1")
    model([task("code", "stop"), task("code", "wait", "stop"), task("code", "next")])

    async def job(s):
        if s["_current_task"]["id"] == "stop":
            raise asyncio.CancelledError
        return {"code_results": [{"result": "ok"}]}

    worker("code", job)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert result["_task_status"] == {"stop": "cancelled", "wait": "blocked", "next": "succeeded"}
    assert result["_budget"]["peak_concurrency"] == 1
    assert result["_verification"]["status"] != "complete"
    assert {c.get("task_id") for c in result["_verification"]["unmet"]} >= {"stop", "wait"}


def test_model_limit_cools_down_then_recovers(pipeline, monkeypatch):
    state, model, worker = pipeline
    monkeypatch.setenv("AGENT_MAX_MODEL_CONCURRENCY", "4")
    model([task("code", str(i)) for i in range(3)])
    monkeypatch.setenv("AGENT_MAX_CONCURRENCY", "1")
    limits = []

    async def job(_):
        limits.append(graph._reviewer_for(state).budget.model_limit("chat_model_id"))
        if len(limits) == 1:
            return {"code_results": [{"error": "request timed out"}]}
        return {"code_results": [{"result": "ok"}]}

    worker("code", job)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert limits == [4, 2, 3]
    assert result["_budget"]["model_limits"]["chat_model_id"] == 4


def test_model_cap_allows_a_different_model_to_start(pipeline, fake_skills, monkeypatch):
    from backend.skills.base import Skill

    state, model, worker = pipeline
    monkeypatch.setenv("AGENT_MAX_MODEL_CONCURRENCY", "1")
    monkeypatch.setenv("AGENT_MAX_CONCURRENCY", "2")
    model([task("code", "one"), task("code", "two"), task("image_gen", "image")])
    image_started = asyncio.Event()
    order = []

    async def job(s):
        tid = s["_current_task"]["id"]
        order.append(tid)
        if tid == "image":
            image_started.set()
            return {"image_results": [{"url": "example.png"}]}
        await asyncio.wait_for(image_started.wait(), 1)
        return {"code_results": [{"result": "ok"}]}

    fake_skills.register(Skill("image_gen", "Image", "test", worker=job))
    worker("code", job)
    result = asyncio.run(graph.compile_graph().ainvoke(state))
    assert order == ["one", "image", "two"]
    assert result["_budget"]["peak_by_model"] == {"chat_model_id": 1, "image_model_id": 1}
    assert all(s == "succeeded" for s in result["_task_status"].values())


def test_model_plan_event_uses_compiled_ids_and_display_numbers(pipeline, monkeypatch):
    state, model, _ = pipeline
    model([task("analyst", "a"), task("code", "b", 1)])
    events = []

    async def collect(_, kind, data):
        if kind == "plan":
            events.append(data)

    monkeypatch.setattr(graph, "_emit", collect)
    result = asyncio.run(graph.plan_node(state))
    plan, = events
    assert [step["id"] for step in plan["steps"]] == [t["id"] for t in result["tasks"]]
    assert plan["tasks"][-1]["depends_on"] == ["a"]
    assert plan["steps"][-1]["depends_on"] == [2]
