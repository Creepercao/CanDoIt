"""Loopback acceptance check with the official SDK in a separate Python process."""
import asyncio
import os
import secrets
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import uuid4


@asynccontextmanager
async def serving(factory):
    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(factory(url), log_level="error", access_log=False))
        runner = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            while not server.started:
                if runner.done():
                    await runner
                    raise RuntimeError("Loopback server failed to start")
                await asyncio.sleep(0.02)
            yield url
        finally:
            server.should_exit = True
            await runner


async def sdk_peer():
    import httpx
    from a2a.client import A2ACardResolver, ClientConfig, ClientFactory
    from a2a.server.routes import create_agent_card_routes, create_jsonrpc_routes
    from a2a.types import (
        AgentCard, CancelTaskRequest, GetTaskRequest, Role, SendMessageRequest, Task, TaskState,
    )
    from starlette.applications import Starlette
    from starlette.responses import Response

    token = os.environ["A2A_PROBE_TOKEN"]
    auth = "Bearer " + token
    async with httpx.AsyncClient(headers={"Authorization": auth}, trust_env=False) as http:
        card = await A2ACardResolver(http, os.environ["A2A_PROBE_URL"]).get_agent_card()
        assert card.skills[0].id == "policy"
        client = ClientFactory(ClientConfig(streaming=False, httpx_client=http)).create(card)
        try:
            for text in ("question", "wait"):
                req = SendMessageRequest()
                req.message.role = Role.ROLE_USER
                req.message.message_id = uuid4().hex
                req.message.parts.add(text=text)
                req.configuration.return_immediately = text == "wait"
                reply, = [event async for event in client.send_message(req)]
                task = await client.get_task(GetTaskRequest(id=reply.task.id))
                if text == "question":
                    assert task.status.state == TaskState.TASK_STATE_COMPLETED
                    assert task.artifacts[0].parts[0].text == "platform answer"
                else:
                    stopped = await client.cancel_task(CancelTaskRequest(id=task.id))
                    assert stopped.status.state == TaskState.TASK_STATE_CANCELED
        finally:
            await client.close()

    cancelled = asyncio.Event()

    class Handler:
        def __init__(self):
            self.tasks = {}

        async def on_message_send(self, params, context):
            task = Task(id=uuid4().hex, context_id=uuid4().hex)
            task.status.state = TaskState.TASK_STATE_WORKING
            self.tasks[task.id] = (task, params.message.parts[0].text)
            return task

        async def on_get_task(self, params, context):
            task, text = self.tasks[params.id]
            if text == "question":
                task.status.state = TaskState.TASK_STATE_COMPLETED
                task.artifacts.add(artifact_id="answer").parts.add(text="SDK answer")
            return task

        async def on_cancel_task(self, params, context):
            task, text = self.tasks[params.id]
            assert text == "wait"
            task.status.state = TaskState.TASK_STATE_CANCELED
            cancelled.set()
            return task

    def reference(url):
        remote = AgentCard(name="SDK peer", description="Loopback test", version="1.0",
                           default_input_modes=["text/plain"], default_output_modes=["text/plain"])
        remote.capabilities.streaming = False
        remote.supported_interfaces.add(protocol_binding="JSONRPC", protocol_version="1.0", url=url + "/rpc")
        remote.skills.add(id="reply", name="reply", description="Test reply", tags=["test"])
        routes = create_agent_card_routes(remote) + create_jsonrpc_routes(Handler(), "/rpc")
        app = Starlette(routes=routes)

        @app.middleware("http")
        async def authorize(request, call_next):
            if request.method == "POST" and request.headers.get("Authorization") != auth:
                return Response(status_code=401)
            return await call_next(request)

        return app

    async with serving(reference) as url:
        print(url, flush=True)
        await asyncio.wait_for(cancelled.wait(), 15)


async def platform():
    from fastapi import FastAPI
    from backend.interop.client import RemoteAgent
    from backend.interop.server import install
    from backend.interop.tasks import TaskStore

    token = secrets.token_urlsafe(32)

    async def answer(text):
        if text == "wait":
            await asyncio.sleep(10)
        return "platform answer"

    def make_app(url):
        os.environ.update(A2A_PUBLIC_URL=url, A2A_TOKEN=token)
        app = FastAPI()
        install(app, store=TaskStore(answer))
        return app

    async with serving(make_app) as url:
        env = dict(os.environ, A2A_PROBE_URL=url, A2A_PROBE_TOKEN=token)
        if env.get("A2A_SDK_PATH"):
            env["PYTHONPATH"] = str(Path(env["A2A_SDK_PATH"]).resolve())
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "backend.tools.verify_a2a", "--peer", env=env,
            stdout=asyncio.subprocess.PIPE,
        )
        try:
            endpoint = (await asyncio.wait_for(child.stdout.readline(), 30)).decode().strip()
            if not endpoint.startswith("http://127.0.0.1:"):
                raise RuntimeError("SDK peer failed to start")
            print("PASS official SDK discovery, submission, task lookup and cancellation")
            assert await RemoteAgent(endpoint, token).ask("question") == "SDK answer"
            try:
                await RemoteAgent(endpoint, token, timeout=1).ask("wait")
            except TimeoutError:
                pass
            else:
                raise AssertionError("Expected a timeout")
            assert await asyncio.wait_for(child.wait(), 10) == 0
            print("PASS outbound discovery, authenticated task polling, artifact and timeout cancellation")
        finally:
            if child.returncode is None:
                child.kill()
                await child.wait()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    asyncio.run(sdk_peer() if "--peer" in sys.argv else platform())
