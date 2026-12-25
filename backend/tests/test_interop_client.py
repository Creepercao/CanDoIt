import asyncio
import json

import httpx
import pytest

from backend.interop.client import PeerError, RemoteAgent
from backend.interop.server import agent_card

BASE = "https://remote.example"
TOKEN = "remote-test-" + "x" * 24


def peer(callback, *, timeout=2):
    return RemoteAgent(BASE, TOKEN, timeout=timeout, transport=httpx.MockTransport(callback))


def responder(methods, *, change_id=False):
    def respond(request):
        if request.method == "GET":
            assert "authorization" not in request.headers
            return httpx.Response(200, json=agent_card(BASE))
        assert request.headers["Authorization"] == "Bearer " + TOKEN
        data = json.loads(request.content)
        methods.append(data["method"])
        task = {"id": "t", "status": {"state": "TASK_STATE_WORKING"}}
        if data["method"] == "SendMessage":
            assert data["params"]["message"]["parts"] == [{"text": "hello"}]
            result = {"task": task}
        else:
            assert data["params"]["id"] == "t"
            result = {"id": "other" if change_id else "t",
                      "status": {"state": "TASK_STATE_COMPLETED"},
                      "artifacts": [{"parts": [{"text": "a"}, {"text": "b"}]}]}
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})

    return respond


def test_discover_poll_and_map():
    calls = []
    assert asyncio.run(peer(responder(calls)).ask("hello")) == "a\nb"
    assert calls == ["SendMessage", "GetTask"]
    with pytest.raises(PeerError, match="task ID"):
        asyncio.run(peer(responder([], change_id=True)).ask("hello"))


def test_deadline_and_local_cancel_propagate():
    calls = []
    with pytest.raises(TimeoutError):
        asyncio.run(peer(responder(calls), timeout=0.08).ask("hello"))
    assert calls == ["SendMessage", "CancelTask"]

    async def check():
        calls.clear()
        job = asyncio.create_task(peer(responder(calls)).ask("hello"))
        await asyncio.sleep(0.02)
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert calls == ["SendMessage", "CancelTask"]

    asyncio.run(check())


@pytest.mark.parametrize("target", ["https://elsewhere.example", "https://remote.example:8443",
                                    "http://remote.example", "https://user@remote.example"])
def test_card_cannot_redirect_credentials(target):
    def bad(request):
        assert request.method == "GET" and "authorization" not in request.headers
        return httpx.Response(200, json=agent_card(target))

    with pytest.raises(PeerError, match="same-origin"):
        asyncio.run(peer(bad).ask("hello"))


def test_redirect_and_oversized_card_rejected():
    for response in [httpx.Response(307, headers={"Location": "https://other.example"}),
                     httpx.Response(200, content=b"x" * 262145)]:
        with pytest.raises(PeerError):
            asyncio.run(peer(lambda request: response).ask("hello"))
