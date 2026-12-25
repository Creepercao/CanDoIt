"""A2A 1.0 JSON-RPC client for a fixed, administrator-approved peer."""
import asyncio
import json
from uuid import uuid4

import httpx

from .config import CARD_PATH, credential, origin


class PeerError(Exception):
    pass


def _object(value):
    if not isinstance(value, dict):
        raise PeerError("Invalid response object")
    return value


def _parts(value):
    if not isinstance(value, list) or not value:
        raise PeerError("Expected nonempty list")
    return [_object(item) for item in value]


def _text(parts):
    values = []
    for part in _parts(parts):
        text = part.get("text")
        if (not isinstance(text, str) or not text.strip()
                or part.get("mediaType", "text/plain") != "text/plain"
                or {"url", "raw", "data"}.intersection(part)):
            raise PeerError("Only plain text responses are supported")
        values.append(text)
    return "\n".join(values)


class RemoteAgent:
    def __init__(self, url, token, *, timeout=30, transport=None):
        self.base = origin(url)
        self.token = credential(token)
        self.timeout = timeout
        self.transport = transport

    async def _request(self, http, method, url, **kwargs):
        async with http.stream(method, url, **kwargs) as response:
            if response.status_code != 200:
                raise PeerError(f"Peer HTTP status {response.status_code}")
            data = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=16384):
                if len(data) + len(chunk) > 262144:
                    raise PeerError("Peer response too large")
                data.extend(chunk)
            try:
                return _object(json.loads(data))
            except (ValueError, RecursionError):
                raise PeerError("Invalid peer JSON") from None

    async def _discover(self, http):
        card = await self._request(http, "GET", self.base + CARD_PATH)
        for interface in _parts(card.get("supportedInterfaces")):
            if interface.get("protocolBinding") != "JSONRPC" or interface.get("protocolVersion") != "1.0":
                continue
            path = interface.get("url")
            if not isinstance(path, str):
                continue
            url = httpx.URL(path)
            if (not url.userinfo and not url.fragment and not url.query
                    and url.copy_with(path="/") == httpx.URL(self.base + "/")):
                return url
        raise PeerError("No same-origin A2A 1.0 JSONRPC interface")

    async def _rpc(self, http, url, method, params):
        request_id = uuid4().hex
        reply = await self._request(
            http, "POST", url,
            headers={"Authorization": "Bearer " + self.token, "A2A-Version": "1.0"},
            json={"jsonrpc": "2.0", "id": request_id, "method": method, "params": params},
        )
        if reply.get("jsonrpc") != "2.0" or reply.get("id") != request_id or "error" in reply:
            raise PeerError("Invalid or unsuccessful RPC response")
        return _object(reply.get("result"))

    async def ask(self, text):
        if not isinstance(text, str) or not text.strip() or len(text) > 1000:
            raise ValueError("Expected 1 to 1000 characters")
        task_id = None
        async with httpx.AsyncClient(transport=self.transport, trust_env=False,
                                     follow_redirects=False, timeout=self.timeout) as http:
            try:
                async with asyncio.timeout(self.timeout):
                    url = await self._discover(http)
                    result = await self._rpc(http, url, "SendMessage", {
                        "message": {"role": "ROLE_USER", "messageId": uuid4().hex,
                                    "parts": [{"text": text}]},
                        "configuration": {"returnImmediately": True, "acceptedOutputModes": ["text/plain"]},
                    })
                    if "message" in result and "task" not in result:
                        msg = _object(result["message"])
                        if msg.get("role") != "ROLE_AGENT":
                            raise PeerError("Expected an agent reply")
                        return _text(msg.get("parts"))
                    task = _object(result.get("task"))
                    while True:
                        key = task.get("id")
                        if not isinstance(key, str) or not key or (task_id and task_id != key):
                            raise PeerError("Invalid peer task ID")
                        state = _object(task.get("status")).get("state")
                        if state == "TASK_STATE_COMPLETED":
                            return "\n".join(_text(a.get("parts")) for a in _parts(task.get("artifacts")))
                        if state not in ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING"):
                            raise PeerError("Remote task did not complete")
                        task_id = key
                        await asyncio.sleep(0.2)
                        task = await self._rpc(http, url, "GetTask", {"id": task_id})
            except (TimeoutError, httpx.TimeoutException, asyncio.CancelledError):
                if task_id:
                    try:
                        await asyncio.wait_for(self._rpc(http, url, "CancelTask", {"id": task_id}), 2)
                    except Exception:
                        pass  # Best effort. Preserve the original cancellation or timeout.
                raise
