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
