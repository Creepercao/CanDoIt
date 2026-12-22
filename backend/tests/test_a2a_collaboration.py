"""Offline V1/V2 replay with real DAG workers and scripted model and search I/O."""
import asyncio
import json
import os
import time
from types import SimpleNamespace

import pytest

from backend import research_cache
from backend.agents import builtin_workers as workers, graph_flow, orchestrator
from backend.agents.a2a import collaboration as coop, current_context
from backend.agents.agent_loader import load_builtin_agents
from backend.observability import track_run

SUBMIT = {"tool": "submit_artifact"}
ASK = {"tool": "ask_agent", "target": "research", "request": "请补查2023年销量及来源"}
REVISE = {"tool": "request_revision", "target": "analyst", "request": "请统一为辆并复核"}
DELEGATE = {"tool": "delegate_task", "target": "analyst", "request": "请提取年度销量"}


class Replay:
    def __init__(self, case, script):
        self.case = case
        self.script = {name: list(actions) for name, actions in script.items()}
        self.calls = []
        self.searches = []
        self.rendered = []
        self.decisions = []
        self.initial = {
            "complete": "2022=100辆，2023=200辆，2024=300辆",
            "missing": "2022=100辆，2024=300辆",
            "conflict": "2022=100辆，2023=0.02万辆，2024=300辆",
            "unavailable": "2022=100辆，2024=300辆",
        }[case]

    async def search(self, state, llm, prompt_text, **kwargs):
        self.searches.append(prompt_text)
        text = self.initial
        if current_context() and current_context().incoming:
            text = "" if self.case == "unavailable" else "2023=200辆"
        return dict(sources=[{"title": "年报", "url": "https://example.com/sales"}],
                    text=text, findings=[], structured_data=None, rounds=1, hops=[], gaps=[])

    async def render(self, **kwargs):
        self.rendered.append(kwargs)
        return {"url": "/outputs/test.png"}

    async def ainvoke(self, messages):
        ctx = current_context()
        agent = ctx.agent
        prompt = messages[-1].content
        if len(messages) == 2:
            self.decisions.append((agent, prompt))
            script = self.script.get(agent, [])
            action = script.pop(0) if script else SUBMIT
            if isinstance(action, Exception):
                raise action
            answer = action if isinstance(action, str) else json.dumps(action, ensure_ascii=False)
        elif agent == "research":
            answer = "2023=200辆" if ctx.incoming else self.initial
        elif agent == "analyst":
            revised = "请统一为辆并复核" in prompt and "0.02" in prompt
            conflict = "0.02" in prompt and not revised
            middle = "2023=200" in prompt or conflict or revised
            labels = ["2022", "2023", "2024"] if middle else ["2022", "2024"]
            values = [100, 0.02 if conflict else 200, 300] if middle else [100, 300]
            answer = json.dumps({"viable": True, "title": "销量", "chart_type": "bar",
                                 "labels": labels, "y_label": "混合单位" if conflict else "辆",
                                 "datasets": [{"label": "销量", "values": values}]}, ensure_ascii=False)
        elif agent == "ppt_planner":
            self.planner_input = prompt
            answer = json.dumps({"title": "年度销量", "slides": [{"index": 1, "title": "销量"}]})
        else:
            raise AssertionError(agent)
        self.calls.append([m.content for m in messages] + [answer])
        return SimpleNamespace(content=answer, usage_metadata={"total_tokens": 23})


@pytest.fixture
def replay(monkeypatch, fake_skills, safety_env):
    from backend.mcp_adapter import mcp_manager

    for skill in load_builtin_agents():
        fake_skills.register(skill)
    monkeypatch.setenv("AGENT_LOCAL_A2A", "1")
    monkeypatch.setenv("AGENT_A2A_MAX_ROUNDS", "5")
    monkeypatch.setenv("AGENT_MAX_REPLANS", "0")
    monkeypatch.setenv("AGENT_MEMORY", "0")
    monkeypatch.setenv("AGENT_TASK_MAX_ATTEMPTS", "2")
    monkeypatch.setattr(mcp_manager, "preferred_research_tools", lambda: [])

    async def nothing(*_):
        return None

    monkeypatch.setattr(research_cache, "get_knowledge_base", lambda: None)
    monkeypatch.setattr(research_cache, "get_research_cache",
                        lambda: SimpleNamespace(get_similar=nothing, store=nothing))

    def run(case="complete", script=None, enabled=True, agents=("research", "analyst", "chart")):
        io = Replay(case, script or {})
        monkeypatch.setenv("AGENT_A2A_AUTONOMY", "1" if enabled else "0")
        monkeypatch.setattr(workers, "_get_chat_llm", lambda *_: io)
        monkeypatch.setattr(coop, "create_chat_model", lambda **_: io)
        monkeypatch.setattr(workers, "_iterative_web_research", io.search)
        monkeypatch.setattr(workers, "generate_chart", io.render)

        async def plan(_):
            return {"tasks": [{"id": name, "agent": name, "prompt": "年度销量"} for name in agents]}

        monkeypatch.setattr(orchestrator, "supervisor_node", plan)
        state = orchestrator.make_initial_state(user_request="绘制2022到2024年每年销量，统一用辆")
        start = time.monotonic()
        try:
            with track_run(state["run_id"]) as trace:
                result = asyncio.run(graph_flow.compile_graph().ainvoke(state))
            io.elapsed = time.monotonic() - start
            io.peers = trace.chain.find("a2a")
            io.events = trace.extra.get("collaboration_events", [])
            json.dumps(result)
            return io, result
        finally:
            graph_flow.release_reviewer(state["run_id"])

    return run


@pytest.fixture(scope="module")
def tokenizer():
    if os.getenv("A2A_REPLAY_TOKENS") == "1":
        from dashscope.tokenizers.tokenizer import get_tokenizer
        return get_tokenizer("qwen-turbo")
    return None


@pytest.mark.parametrize("case", ["complete", "missing", "conflict", "unavailable"])
def test_compare(replay, case, tokenizer):
    script = {}
    if case in ("missing", "unavailable"):
        script["analyst"] = [ASK, SUBMIT]
    if case == "conflict":
        script["chart"] = [REVISE, SUBMIT]

    for version in (1, 2):
        io, result = replay(case, script, enabled=version == 2)
        exact = bool(io.rendered and io.rendered[0]["datasets"][0]["values"] == [100, 200, 300])
        tokens = sum(len(tokenizer.encode(s)) for call in io.calls for s in call) if tokenizer else None
        print(f"replay {case} v{version} exact={exact} calls={len(io.calls)} peers={len(io.peers)} "
              f"ms={io.elapsed*1000:.1f} tokens={tokens}")
        if version == 1:
            assert not io.decisions and not io.peers
            assert exact == (case == "complete")
            continue
        records = result["_collaboration"]
        decisions = [e for e in io.events if e["phase"] == "round"]
        assert len(decisions) == sum(len(r["rounds"]) for r in records.values())
        assert all(e["tokens"] == 23 for e in decisions)
        assert {e["span_id"] for e in io.events if e["phase"] == "requested"} == {
            s.span_id for s in io.peers}
        assert records["research"]["stop"] == "submitted"
        if case == "complete":
            assert exact and not io.peers and len(io.searches) == 1
            assert all(len(r["rounds"]) == 1 for r in records.values())
        elif case == "unavailable":
            assert not io.rendered and len(io.searches) == 2
            assert result["_task_status"]["chart"] == "blocked"
            assert records["analyst"]["stop"] == "no_evidence"
            assert "2023" in coop.gap_notice(result)
            assert "2023" in orchestrator.recovery._gap_digest(result["_verification"])
        else:
            assert exact and len(io.peers) == 1 and len(io.rendered) == 1
            owner = "chart" if case == "conflict" else "analyst"
            first, last = records[owner]["rounds"]
            assert first["message_id"] == io.peers[0].attributes["message_id"]
            assert first["reply_id"] == io.peers[0].attributes["reply_id"]
            assert last["tool"] == "submit_artifact" and last["tokens"] == 23
            assert not coop.gap_notice(result)
            if case == "conflict":
                assert io.peers[0].name == "revision"
                assert io.rendered[0]["y_label"] == "辆"
                assert "0.02" in next(p for a, p in io.decisions if a == "chart")
            else:
                assert "2023" in io.searches[-1]
                assert "2023=200" in [p for a, p in io.decisions if a == "analyst"][-1]


def test_discover_then_delegate(replay):
    io, result = replay(script={"research": [{"tool": "discover_agents"}, DELEGATE, SUBMIT]})
    record = result["_collaboration"]["research"]
    assert record["stop"] == "submitted" and len(record["rounds"]) == 3
    assert list(record["rounds"][0]["agents"]) == ["analyst"]
    assert io.peers[0].name == "delegate"
    assert result["_task_outputs"]["research"]["analyst_results"][0]["structured_data"]
    assert len(io.rendered) == 1


def test_chart_refreshes_analysis_after_new_evidence(replay):
    io, result = replay("missing", {"chart": [ASK, REVISE, SUBMIT]})
    assert [peer.name for peer in io.peers] == ["ask", "revision"]
    assert io.rendered[0]["datasets"][0]["values"] == [100, 200, 300]
    assert result["_collaboration"]["chart"]["stop"] == "submitted"


@pytest.mark.parametrize("case,actions,reason", [
    ("missing", [ASK, SUBMIT], "unverified_chart"),
    ("conflict", [SUBMIT], "unverified_chart"),
    ("conflict", [DELEGATE, SUBMIT], "no_evidence"),
])
def test_unresolved_chart_inputs_are_not_rendered(replay, case, actions, reason):
    io, result = replay(case, {"chart": actions})
    assert not io.rendered and coop.gap_notice(result)
    assert result["_collaboration"]["chart"]["stop"] == reason


@pytest.mark.parametrize("actions,reason", [
    ([{"tool": "report_issue", "issue": "2023年统计口径无法统一"}], "reported"),
    ([ASK, ASK], "repeated_request"),
    ([{**ASK, "target": "code"}], "invalid_target"),
    (["invalid-json"], "invalid_action"),
    ([{"tool": "discover_agents"}] * 2, "repeated_discovery"),
    ([ASK, RuntimeError("bad response")], "decision_error"),
])
def test_bounded_handoff(replay, actions, reason):
    io, result = replay(script={"analyst": actions})
    assert result["_collaboration"]["analyst"]["stop"] == reason
    assert len(io.peers) <= 1 and not io.rendered
    assert coop.gap_notice(result)
    assert result["_task_status"]["analyst"] == "failed"


def test_limit_and_budget(replay, monkeypatch):
    monkeypatch.setenv("AGENT_A2A_MAX_ROUNDS", "1")
    io, result = replay(script={"analyst": [ASK]})
    assert result["_collaboration"]["analyst"]["stop"] == "round_limit"
    assert not io.rendered
    monkeypatch.setenv("AGENT_MAX_STEPS", "2")
    io, result = replay(script={"analyst": [ASK]}, agents=("research", "analyst"))
    assert result["_collaboration"]["analyst"]["stop"] == "budget"
    assert result["_budget"]["steps"] == 2 and len(io.searches) == 1


def test_decision_budget_never_falls_back_to_unmetered_work(replay, monkeypatch):
    monkeypatch.setattr(Replay, "max_tokens", 100, raising=False)
    monkeypatch.setenv("AGENT_MAX_TOKENS", "2000")
    io, result = replay(agents=("research",))
    assert len(io.calls) == 1 and not io.decisions
    assert result["_collaboration"]["research"]["stop"] == "budget"
    assert result["_budget"]["denied_calls"] == 1
    assert "Token" in coop.gap_notice(result)


def test_ppt_delegates_before_planning(replay, monkeypatch, fake_skills):
    from backend.tools import ppt_run_store

    plans = {}
    monkeypatch.setattr(ppt_run_store, "save_plan", plans.__setitem__)

    async def render_stub(state):
        task = state["_current_task"]
        return {"skill_outputs": {task["agent"]: [{"html": "ok", "slide_index": task.get("slide_index")}]}}

    for name in ("ppt_slide", "ppt_assembler"):
        monkeypatch.setattr(fake_skills.get(name), "worker", render_stub)
    io, result = replay(agents=("research", "ppt_planner"),
                        script={"ppt_planner": [DELEGATE, SUBMIT]})
    assert "[100, 200, 300]" in io.planner_input
    assert len(plans) == 1 and len(io.peers) == 1
    assert set(result["_collaboration"]) == {"research", "ppt_planner"}
    assert result["skill_outputs"]["ppt_assembler"]


def test_ppt_denied_budget_never_writes_fallback_plan(replay, monkeypatch, fake_skills):
    from backend.tools import ppt_run_store

    plans = {}
    monkeypatch.setattr(ppt_run_store, "save_plan", plans.__setitem__)
    monkeypatch.setenv("AGENT_MAX_TOKENS", "1")
    monkeypatch.setattr(fake_skills.get("ppt_planner"), "depends_on", [])
    io, result = replay(enabled=False, agents=("ppt_planner",))
    assert result["_task_status"] == {"ppt_planner": "failed"}
    assert not io.calls and not plans
    assert result["_budget"]["denied_calls"] == 1 and result["_budget"]["retries"] == 0


def test_approval_handoff(replay, monkeypatch):
    from backend.safety import SafetyReviewer
    from backend.safety.policy import PolicyDecision

    original = SafetyReviewer.review_action

    def check(self, task):
        if task.get("sender"):
            return PolicyDecision("action", decision="review", risk="high")
        return original(self, task)

    received = []

    async def propose(goal, tasks, state, verdict, reviewer):
        received.append(orchestrator.recovery._gap_digest(verdict))
        return [], "none", ""

    monkeypatch.setenv("AGENT_MAX_REPLANS", "1")
    monkeypatch.setattr(orchestrator, "_propose_recovery", propose)
    monkeypatch.setattr(SafetyReviewer, "review_action", check)
    io, result = replay(script={"analyst": [ASK]})
    assert result["_collaboration"]["analyst"]["stop"] == "approval"
    assert len(received) == 1 and "需要人工审批" in received[0] and "2023" in received[0]
    assert len(io.searches) == 1 and not io.rendered


def test_fallback_and_redaction(replay):
    io, result = replay(script={"analyst": [RuntimeError("offline")]})
    assert result["_collaboration"]["analyst"]["stop"] == "fallback_v1"
    assert len(io.rendered) == 1
    secret = "sk-abcdefghijklmnopqrstuvwxyz"
    _, result = replay(script={"analyst": [{"tool": "report_issue", "issue": "key=" + secret}]})
    assert secret not in json.dumps(result["_collaboration"])
    assert secret not in coop.gap_notice(result)
