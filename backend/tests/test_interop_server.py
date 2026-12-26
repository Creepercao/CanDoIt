import asyncio
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.interop.config import CARD_PATH
from backend.interop.server import install
from backend.interop.tasks import TaskStore


TOKEN = "test-" + "x" * 30


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch):
    for name in ("A2A_PEER_TOKENS", "A2A_TOKEN", "A2A_TASK_DB"):
        monkeypatch.delenv(name, raising=False)


def test_disabled_and_misconfigured(monkeypatch):
    monkeypatch.delenv("A2A_PUBLIC_URL", raising=False)
    app = FastAPI()
    install(app)
    with TestClient(app) as client:
        assert client.get(CARD_PATH).status_code == 404
        assert client.post("/a2a").status_code == 404
    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.delenv("A2A_TOKEN", raising=False)
    with pytest.raises(ValueError):
        install(app)
    monkeypatch.setenv("A2A_PUBLIC_URL", "http://peer.example")
    with pytest.raises(ValueError, match="HTTPS"):
        install(app)


@pytest.fixture
def client(monkeypatch):
    async def handler(text):
        if text == "wait":
            await asyncio.sleep(30)
        return "reply " + text

    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.setenv("A2A_TOKEN", TOKEN)
    app = FastAPI()
    install(app, store=TaskStore(handler))
    with TestClient(app, headers={"Authorization": "Bearer " + TOKEN}) as connection:
        yield connection


def rpc(client, method, **params):
    obj = {"jsonrpc": "2.0", "id": 7, "method": method, "params": params}
    response = client.post("/a2a", json=obj).json()
    assert response["id"] == 7
    return response


def message(text):
    return {"role": "ROLE_USER", "messageId": "q", "parts": [{"text": text}]}


def test_card_auth_and_validation(client):
    card = client.get(CARD_PATH, headers={"Host": "other.example"}).json()
    assert TOKEN not in str(card)
    assert card["supportedInterfaces"][0]["url"] == "https://peer.example/a2a"
    assert client.post("/a2a", headers={"Authorization": "Bearer invalid"}).status_code == 401
    assert client.post("/a2a", content=b"a" * 32769).status_code == 413
    assert client.post("/a2a", content=b"{").json()["error"]["code"] == -32700
    assert rpc(client, "GetTask", id="missing")["error"]["code"] == -32001
    msg = message("file")
    msg["parts"][0]["url"] = "https://invalid.example"
    assert rpc(client, "SendMessage", message=msg)["error"]["code"] == -32005
    client.headers["A2A-Version"] = "0.3"
    assert rpc(client, "SendMessage", message=message("q"))["error"]["code"] == -32009


def test_result_and_replay(client):
    task = rpc(client, "SendMessage", message=message("q"))["result"]["task"]
    assert task["artifacts"][0]["parts"] == [{"text": "reply q"}]
    assert rpc(client, "GetTask", id=task["id"])["result"] == task
    assert rpc(client, "SendMessage", message=message("q"))["result"]["task"] == task
    assert rpc(client, "CancelTask", id=task["id"])["error"]["code"] == -32002


def test_immediate_and_cancel(client):
    task = rpc(client, "SendMessage", message=message("wait"),
               configuration={"returnImmediately": True})["result"]["task"]
    assert task["status"]["state"] == "TASK_STATE_SUBMITTED"
    cancelled = rpc(client, "CancelTask", id=task["id"])["result"]
    assert cancelled["status"]["state"] == "TASK_STATE_CANCELED"
    assert rpc(client, "GetTask", id=task["id"])["result"] == cancelled


def test_persistent_endpoint_survives_restart(tmp_path, monkeypatch):
    from backend.customer_service import SupportStore

    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.setenv("A2A_TOKEN", TOKEN)
    path = tmp_path / "private" / "tasks.sqlite"
    monkeypatch.setenv("A2A_TASK_DB", str(path))
    monkeypatch.setattr("backend.api.customer_service.get_store",
                        lambda: SupportStore(tmp_path / "rules.sqlite"))

    def restart():
        app = FastAPI()
        install(app)
        return TestClient(app, headers={"Authorization": "Bearer " + TOKEN})

    with restart() as first:
        task = rpc(first, "SendMessage", message=message("舒缓面霜多少克？"))["result"]["task"]
        assert "50 克" in task["artifacts"][0]["parts"][0]["text"]
    with restart() as second:
        assert rpc(second, "GetTask", id=task["id"])["result"] == task
        assert rpc(second, "SendMessage", message=message("舒缓面霜多少克？"))["result"]["task"] == task
        assert rpc(second, "SendMessage", message=message("退款规则"))["error"]["code"] == -32602
    assert TOKEN.encode() not in path.read_bytes()


def test_public_storage_and_silent_fallback_are_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.setenv("A2A_TOKEN", TOKEN)
    monkeypatch.setattr("backend.api.OUTPUTS_DIR", tmp_path)
    for path in (str(tmp_path / "public.db"), ":memory:"):
        monkeypatch.setenv("A2A_TASK_DB", path)
        with pytest.raises(ValueError, match="private file"):
            install(FastAPI())


@pytest.mark.parametrize("persistent", [False, True])
def test_peer_identity_is_from_header_only_and_tasks_are_isolated(tmp_path, monkeypatch, persistent):
    from backend.customer_service import SupportStore

    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.setenv("A2A_PEER_TOKENS", json.dumps({"a": TOKEN, "b": TOKEN + "b"}))
    monkeypatch.setattr("backend.api.customer_service.get_store",
                        lambda: SupportStore(tmp_path / "rules.sqlite"))
    if persistent:
        monkeypatch.setenv("A2A_TASK_DB", str(tmp_path / "tasks.sqlite"))
    app = FastAPI()
    install(app)
    with TestClient(app, headers={"Authorization": "Bearer " + TOKEN}) as http:
        assert TOKEN not in http.get(CARD_PATH).text
        a = rpc(http, "SendMessage", message=message("舒缓面霜多少克？"))["result"]["task"]
        http.headers["Authorization"] = "Bearer " + TOKEN + "b"
        for action in ("GetTask", "CancelTask"):
            assert rpc(http, action, id=a["id"], peer="a")["error"]["code"] == -32001
        b = rpc(http, "SendMessage", message=message("退换规则"))["result"]["task"]
        assert b["id"] != a["id"]
        assert rpc(http, "GetTask", id=b["id"])["result"] == b
    if persistent:
        monkeypatch.setenv("A2A_PEER_TOKENS", json.dumps({"a": TOKEN + "rotated"}))
        new_app = FastAPI()
        install(new_app)
        with TestClient(new_app, headers={"Authorization": "Bearer " + TOKEN}) as http:
            assert http.post("/a2a").status_code == 401
            http.headers["Authorization"] += "rotated"
            assert rpc(http, "GetTask", id=a["id"])["result"] == a


@pytest.mark.parametrize("raw", [
    "[]", '{"default": "short"}', '{"a": 1}', json.dumps({"x": TOKEN, "y": TOKEN}),
    '{"a":"' + TOKEN + '","a":"' + TOKEN + '2"}',
])
def test_invalid_peers_prevent_startup(monkeypatch, raw):
    monkeypatch.setenv("A2A_PUBLIC_URL", "https://peer.example")
    monkeypatch.setenv("A2A_PEER_TOKENS", raw)
    with pytest.raises(ValueError):
        install(FastAPI())
