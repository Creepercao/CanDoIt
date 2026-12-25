"""Opt-in queue acceptance check. Run as a module in a fresh process."""
from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import uuid
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def services(simulate):
    if not simulate:
        if not os.getenv("REDIS_URL", "").startswith(("redis://", "rediss://")) or not os.getenv(
            "CELERY_BROKER_URL", ""
        ).startswith(("amqp://", "amqps://")):
            raise SystemExit("Set REDIS_URL and CELERY_BROKER_URL for dedicated test services")
        yield
        return

    import fakeredis

    with fakeredis.TcpFakeServer(("127.0.0.1", 0)) as server:
        server.daemon_threads = True
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        url = f"redis://127.0.0.1:{server.server_address[1]}"
        os.environ.update(REDIS_URL=url + "/0", CELERY_BROKER_URL=url + "/1")
        try:
            yield
        finally:
            server.shutdown()
            thread.join()


def configure():
    # Configure the environment before importing the backend singletons.
    import backend.api
    from backend.mq.celery_app import app
    from kombu import Exchange, Queue

    backend.api.OUTPUTS_DIR = Path(os.environ["PROBE_DIR"])
    name = os.environ["PROBE_QUEUE"]
    queues = [
        Queue(key, Exchange(key, durable=False, auto_delete=True),
              routing_key=key, durable=False, auto_delete=True)
        for key in (name, name + "_copy")
    ]
    app.conf.update(task_default_queue=name, task_queues=queues,
                    worker_enable_remote_control=False, task_ignore_result=True,
                    worker_send_task_events=False)
    return app


async def graph(payload, labels):
    """Use real approvals and collaboration events without any model calls."""
    from backend.agents.a2a import AgentCard, LocalBus
    from backend.mq import get_event_bus
    from backend.mq.decisions import get_approval_store

    store = get_approval_store()
    rid = payload["run_id"]
    assert "_dispatch_id" not in payload
    # A second graph invocation is a failure even if the final replies match.
    marker(rid, "owner").touch(exist_ok=False)
    aid = "approval_" + rid
    await get_event_bus().publish(rid, "approval_required", {"approval_id": aid})
    await store.register(aid, {"approval_id": aid, "run_id": rid})
    try:
        decision = await store.wait(aid, timeout=45)
        if not decision or not decision["approved"] or decision["run_id"] != rid:
            raise RuntimeError("Missing or mismatched decision")
    finally:
        await store.forget(aid)

    async def handle(request):
        return {"text": "response"}

    cards = {k: AgentCard(k, k, k, k + "_results") for k in ("a", "b")}
    async with LocalBus(rid, cards, handle) as local:
        with local.bind("a", "root") as ctx:
            await ctx.ask("b", "question")
    yield {"event": "_agent_loop_done", "data": {"state": dict(payload, final_response="OK")}}


def marker(rid, kind):
    return Path(os.environ["PROBE_DIR"]) / f"{rid}.{kind}"


def serve(role):
    app = configure()
    from backend.agents import runner
    from backend.mq import worker

    original = worker.run_in_worker

    async def observed(payload):
        result = await original(payload)
        if result.get("terminal") == "duplicate":
            marker(payload["run_id"], "duplicate").touch(exist_ok=False)
        return result

    worker.run_in_worker = observed
    worker.bootstrap = lambda: None
    runner.stream_run = graph
    queue = os.environ["PROBE_QUEUE"] + ("_copy" if role == "copy" else "")
    app.worker_main(["worker", "-Q", queue, "-n", queue + "@%h", "--pool=solo",
                     "--concurrency=1", "--without-gossip", "--without-mingle",
                     "--without-heartbeat", "--loglevel=WARNING"])


@contextmanager
def process(role):
    child = subprocess.Popen(
        [sys.executable, "-m", "backend.tools.verify_run_queue", "--worker", role],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        yield
    finally:
        child.terminate()
        try:
            child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


async def scenario(cancel):
    from fastapi import HTTPException
    from backend.api import run_events as api
    from backend.mq import get_event_bus
    from backend.mq.decisions import get_approval_store
    from backend.observability import get_run

    bus, store = get_event_bus(), get_approval_store()
    result = await api.create_run(api.AsyncRunRequest(message="queue probe"))
    rid = result["run_id"]
    aid = "approval_" + rid
    try:
        assert result["mode"] == "celery", "Unexpected inline fallback"
        while not any(p.get("run_id") == rid for p in await store.pending()):
            await asyncio.sleep(0.1)
        # Hold the owner in approval until the other process has actually
        # rejected its copy. A missing delivery must not count as a pass.
        while not marker(rid, "duplicate").exists():
            if await bus.status(rid) != "running":
                raise AssertionError("Owner status changed during duplicate delivery")
            await asyncio.sleep(0.1)
        assert marker(rid, "owner").exists() and get_run(rid) is None
        assert (await api.run_status(rid))["dispatch_pending"] is False
        # Drop the original stream while the worker is still paused. Resume
        # from the actual received cursor, even if the initial query is stale.
        initial = await api.run_events(rid, last_event_id="")
        try:
            frame = await anext(initial.body_iterator)
            assert "event: approval_required" in frame and aid in frame
            cursor = frame.splitlines()[0].removeprefix("id: ")
        finally:
            await initial.body_iterator.aclose()
        if cancel:
            await api.cancel_run(rid, result["cancel_token"])
        else:
            await api.submit_approval(rid, aid, api.ApprovalDecision(approved=True))
            try:
                await api.submit_approval(rid, aid, api.ApprovalDecision(approved=False))
            except HTTPException as exc:
                assert exc.status_code == 409
            else:
                raise AssertionError("Second decision accepted")

        expected = "cancelled" if cancel else "done"
        while await bus.status(rid) != expected or not get_run(rid):
            if await bus.status(rid) == "error":
                raise AssertionError("Worker reported an error")
            await asyncio.sleep(0.1)
        assert not any(p.get("run_id") == rid for p in await store.pending())
        events = [item async for item in bus.stream(rid) if "id" in item]
        assert events[0]["id"] == cursor
        if cancel:
            assert get_run(rid)["status"] == "cancelled"
            assert [item["event"] for item in events[1:]] == ["error"]
        else:
            assert [item["event"] for item in events[1:]] == ["a2a"] * 3 + ["final", "done"]
            assert get_run(rid)["collaboration_events"] == [item["data"] for item in events[1:4]]
        response = await api.run_events(rid, last_id="0-0", last_event_id=cursor)
        frames = [frame async for frame in response.body_iterator if frame.startswith("id: ")]
        assert [frame.splitlines()[0] for frame in frames] == ["id: " + e["id"] for e in events[1:]]
    finally:
        await store.forget(aid)
        await bus.forget(rid)


async def race_reservations():
    """Exercise concurrent Redis clients even if Worker startup is staggered."""
    from backend.mq.bus import CONTROL_TTL, RunEventBus

    rid = "probe_" + uuid.uuid4().hex
    clients = [RunEventBus() for _ in range(8)]
    try:
        assert all(client.backend == "redis" for client in clients)
        results = await asyncio.gather(*(client.prepare_run(rid) for client in clients))
        (token, ticket), = [pair for pair in results if pair]
        redis = clients[0]._redis
        await redis.expire(f"run:control:{rid}", 30)
        assert not await clients[1].take_dispatch(rid, token)
        winners = await asyncio.gather(*(client.take_dispatch(rid, ticket) for client in clients))
        assert sum(winners) == 1
        assert await redis.ttl(f"run:control:{rid}") >= CONTROL_TTL - 5
        assert await clients[1].request_cancel(rid, token)
        print("PASS concurrent reservation, claim and token renewal", flush=True)
    finally:
        await clients[0].forget(rid)
        await asyncio.gather(*(client.close() for client in clients))


async def verify():
    from backend.api import run_events as api
    from backend.mq.bus import worker_bus
    from backend.mq.decisions import worker_approvals
    from backend.mq.dispatch import dispatch_run
    from backend.mq.celery_app import execute_run

    async def require_queue(rid, payload):
        task_id = await dispatch_run(rid, payload)
        if not task_id:
            # Do not start a real inline graph if the test broker is missing.
            from backend.mq import get_event_bus
            await get_event_bus().forget(rid)
            raise RuntimeError("Test queue unavailable")
        # Independent queues force distinct consumers even with prefetch.
        await asyncio.to_thread(execute_run.apply_async, args=(rid, payload),
                                queue=os.environ["PROBE_QUEUE"] + "_copy")
        return task_id

    api.dispatch_run = require_queue
    await asyncio.wait_for(race_reservations(), timeout=20)
    async with worker_bus(), worker_approvals():
        for cancel in (False, True):
            await asyncio.wait_for(scenario(cancel), timeout=60)
            print("PASS duplicate delivery and cancellation" if cancel else
                  "PASS duplicate delivery, approval, history and SSE resume", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--simulate", action="store_true", help="Use local fakeredis TCP services")
    mode.add_argument("--live", action="store_true", help="Use dedicated test Redis and RabbitMQ")
    mode.add_argument("--worker", choices=("original", "copy"), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to enable checks")
    if args.worker:
        serve(args.worker)
        return
    with tempfile.TemporaryDirectory() as directory, services(args.simulate):
        os.environ.update(MQ_BACKEND="celery", AGENT_CHECKPOINT_BACKEND="memory",
                          CELERY_RESULT_BACKEND="", PROBE_DIR=directory,
                          PROBE_QUEUE="probe_" + uuid.uuid4().hex)
        app = configure()
        try:
            with process("original"), process("copy"):
                asyncio.run(verify())
        finally:
            app.close()


if __name__ == "__main__":
    main()
