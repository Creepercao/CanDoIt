"""A2A 1.0 JSON-RPC subset for configured trusted peers."""
import json
import os
import secrets
from pathlib import Path

from fastapi import HTTPException, Request

from .config import CARD_PATH, inbound_peers, origin
from .tasks import RpcError, TaskStore


def agent_card(base):
    return {
        "name": "CanDoIt 客服规则助手", "version": "1.0.0",
        "description": "查询演示店铺已发布规则，默认商品为舒缓面霜，渠道为网页。不操作订单。",
        "supportedInterfaces": [{"url": base + "/a2a", "protocolBinding": "JSONRPC",
                                 "protocolVersion": "1.0"}],
        "securitySchemes": {"bearer": {"httpAuthSecurityScheme": {"scheme": "bearer"}}},
        "securityRequirements": [{"schemes": {"bearer": {}}}],
        "capabilities": {"streaming": False, "pushNotifications": False},
        "defaultInputModes": ["text/plain"], "defaultOutputModes": ["text/plain"],
        "skills": [{"id": "policy", "name": "店铺规则查询", "tags": ["客服", "商品"],
                    "description": "查询规格、活动赠品和退换规则", "examples": ["舒缓面霜多少克？"]}],
    }


def _string(value, limit=256):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise RpcError(-32602, "Invalid text or identifier")
    return value


async def invoke(store, method, params):
    if not isinstance(params, dict):
        raise RpcError(-32602, "Expected object parameters")
    if method == "GetTask":
        return await store.get_task(_string(params.get("id")))
    if method == "CancelTask":
        return await store.cancel_task(_string(params.get("id")))
    if method != "SendMessage":
        raise RpcError(-32601, "Method not found")

    msg, config = params.get("message"), params.get("configuration", {})
    if not isinstance(msg, dict) or not isinstance(config, dict) or msg.get("role") != "ROLE_USER":
        raise RpcError(-32602, "Expected a user message")
    if msg.get("taskId") or msg.get("referenceTaskIds"):
        raise RpcError(-32004, "Only new, independent questions are supported")
    if "taskPushNotificationConfig" in config:
        raise RpcError(-32003, "Push notifications are not supported")
    immediate = config.get("returnImmediately", False)
    modes = config.get("acceptedOutputModes", [])
    if not isinstance(immediate, bool) or not isinstance(modes, list):
        raise RpcError(-32602, "Invalid configuration")
    if modes and "text/plain" not in modes:
        raise RpcError(-32005, "Only text/plain is supported")
    parts = msg.get("parts")
    if not isinstance(parts, list) or not 1 <= len(parts) <= 16:
        raise RpcError(-32602, "Expected message parts")
    for part in parts:
        if (not isinstance(part, dict) or set(part) - {"text", "mediaType", "metadata"}
                or part.get("mediaType", "text/plain") != "text/plain"):
            raise RpcError(-32005, "Only text/plain is supported")
    text = _string("\n".join(_string(p.get("text"), 1000) for p in parts), 1000)
    context = _string(msg["contextId"]) if "contextId" in msg else ""
    task = await store.send_message(_string(msg.get("messageId")), text, context, immediate=immediate)
    return {"task": task}


def _task_store(peer):
    path = os.getenv("A2A_TASK_DB", "").strip()
    if not path:
        return TaskStore()

    from backend.api import OUTPUTS_DIR
    from .ledger import Ledger
    from .shared import SharedTaskStore

    location = Path(path).resolve()
    if path == ":memory:" or location.is_relative_to(OUTPUTS_DIR.resolve()):
        raise ValueError("A2A_TASK_DB must be a private file outside the public outputs directory")
    return SharedTaskStore(Ledger(location, peer))


def install(app, *, store=None):
    base = os.getenv("A2A_PUBLIC_URL")
    if not base:
        return
    card = agent_card(origin(base))
    peers = inbound_peers()
    if store is not None and len(peers) != 1:
        raise ValueError("An injected task store cannot be shared by multiple peers")
    stores = {}
    for name in peers:
        tasks = store or _task_store(name)
        stores[name] = tasks
        app.add_event_handler("shutdown", tasks.close)

    @app.get(CARD_PATH, include_in_schema=False)
    async def discover():
        return card

    @app.post("/a2a", include_in_schema=False)
    async def rpc(request: Request):
        auth = request.headers.getlist("authorization")
        selected = None
        if len(auth) == 1 and auth[0].isascii():
            for name, token in peers.items():
                if secrets.compare_digest(auth[0], "Bearer " + token):
                    selected = stores[name]
        if selected is None:
            raise HTTPException(401, "Unauthorized", headers={"WWW-Authenticate": "Bearer"})
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 32768:
                raise HTTPException(413, "Request too large")
            body.extend(chunk)
        envelope = {"jsonrpc": "2.0", "id": None}
        try:
            try:
                obj = json.loads(body)
            except (ValueError, RecursionError):
                raise RpcError(-32700, "Parse error")
            if (not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0"
                    or type(obj.get("id")) not in (str, int) or not isinstance(obj.get("method"), str)):
                raise RpcError(-32600, "Invalid request")
            envelope["id"] = obj["id"]
            if request.headers.get("A2A-Version", "1.0") != "1.0":
                raise RpcError(-32009, "Unsupported A2A version")
            envelope["result"] = await invoke(selected, obj["method"], obj.get("params", {}))
        except RpcError as exc:
            envelope["error"] = {"code": exc.code, "message": str(exc)}
        return envelope
