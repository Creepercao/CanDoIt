import asyncio

import httpx
from fastapi import FastAPI

from backend.interop.client import RemoteAgent
from backend.interop.server import install
from backend.interop.tasks import TaskStore
from backend.skills.remote_a2a import build_skill


def test_outbound_is_opt_in(monkeypatch):
    monkeypatch.delenv("A2A_REMOTE_URL", raising=False)
    assert build_skill() is None


def test_remote_worker_sends_only_the_task_and_maps_reviewable_output(monkeypatch):
    token = "peer-" + "x" * 30
    for name in ("A2A_REMOTE_URL", "A2A_PUBLIC_URL"):
        monkeypatch.setenv(name, "https://peer.example")
    for name in ("A2A_REMOTE_TOKEN", "A2A_TOKEN"):
        monkeypatch.setenv(name, token)
    seen = []

    async def handler(text):
        seen.append(text)
        return "answer " + token

    app = FastAPI()
    store = TaskStore(handler)
    install(app, store=store)
    peer = RemoteAgent("https://peer.example", token, transport=httpx.ASGITransport(app=app))
    monkeypatch.setattr("backend.skills.remote_a2a.RemoteAgent", lambda *args: peer)
    skill = build_skill()

    async def check():
        state = {"_current_task": {"prompt": "question", "data": "private"},
                 "history": ["hidden"], "user_request": "other"}
        output = await skill.worker(state)
        assert output[skill.result_key][skill.name] == [{"text": "answer «redacted»"}]
        for prompt in ["Bearer " + token, "", "password=abc123456789"]:
            state["_current_task"]["prompt"] = prompt
            assert "error" in (await skill.worker(state))[skill.result_key][skill.name][0]
        assert seen == ["question"]
        await store.close()

    asyncio.run(check())


def test_graph_dispatches_registered_remote_worker(monkeypatch, safety_env, fake_skills):
    from types import SimpleNamespace
    from backend.agents import graph_flow, orchestrator

    monkeypatch.setenv("AGENT_MEMORY", "0")
    monkeypatch.setenv("AGENT_MAX_REPLANS", "0")
    monkeypatch.setenv("A2A_REMOTE_URL", "https://peer.example")
    monkeypatch.setenv("A2A_REMOTE_TOKEN", "x" * 32)
    seen = []

    async def ask(self, text):
        seen.append(text)
        return "查询结果"

    async def plan(_):
        return SimpleNamespace(content='{"plan":[{"step":1,"agent":"remote_a2a","prompt":"商品规格"}]}')

    monkeypatch.setattr(RemoteAgent, "ask", ask)
    monkeypatch.setattr(orchestrator, "create_chat_model", lambda **kw: SimpleNamespace(ainvoke=plan))
    fake_skills.register(build_skill())
    state = orchestrator.make_initial_state(user_request="请询问远程助手商品规格")
    try:
        result = asyncio.run(graph_flow.compile_graph().ainvoke(state))
        assert seen == ["商品规格"]
        assert result["_task_status"]["remote_a2a:1"] == "succeeded"
        assert result["skill_outputs"]["remote_a2a"] == [{"text": "查询结果"}]
    finally:
        graph_flow.release_reviewer(state["run_id"])
