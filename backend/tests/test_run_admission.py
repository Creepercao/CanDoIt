"""Admission invariants shared by inline and queued runs."""
import asyncio

import pytest

from backend.mq.bus import RunEventBus


@pytest.fixture
def bus(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    return RunEventBus()


def test_reservation_is_exclusive_and_separates_capabilities(bus):
    async def check():
        token, ticket = await bus.prepare_run("one")
        assert await bus.prepare_run("one") is None
        assert await bus.status("one") == "running"
        assert not await bus.request_cancel("one", ticket)
        assert not await bus.take_dispatch("one", token)
        results = await asyncio.gather(*(bus.take_dispatch("one", ticket) for _ in range(12)))
        assert sum(results) == 1
        assert await bus.request_cancel("one", token)
        assert await bus.prepare_run("one") is None

    asyncio.run(check())


def test_forgotten_ticket_cannot_start_a_reused_id(bus):
    async def check():
        _, stale = await bus.prepare_run("one")
        await bus.forget("one")
        _, current = await bus.prepare_run("one")
        assert not await bus.take_dispatch("one", stale)
        assert await bus.take_dispatch("one", current)

    asyncio.run(check())


def test_status_distinguishes_queue_wait_without_disclosing_tokens(bus, monkeypatch):
    from backend.api.run_events import run_status

    monkeypatch.setattr("backend.mq.bus._bus", bus)

    async def check():
        token, ticket = await bus.prepare_run("queued")
        pending = await run_status("queued")
        assert pending["status"] == "running" and pending["dispatch_pending"] is True
        assert token not in str(pending) and ticket not in str(pending)
        assert await bus.take_dispatch("queued", ticket)
        assert (await run_status("queued"))["dispatch_pending"] is False
        await bus.mark("queued", "done")
        assert (await run_status("queued"))["dispatch_pending"] is False

    asyncio.run(check())


def test_reservation_failure_never_falls_back_to_local_execution(bus, monkeypatch):
    from fastapi import HTTPException
    from backend.api import run_events

    class Unavailable:
        def pipeline(self):
            raise ConnectionError("offline")

    monkeypatch.setattr("backend.mq.bus._bus", bus)
    monkeypatch.setattr(bus, "_redis", Unavailable())
    with pytest.raises(HTTPException) as error:
        asyncio.run(run_events.create_run(run_events.AsyncRunRequest(message="test")))
    assert error.value.status_code == 503
    with pytest.raises(ConnectionError):
        asyncio.run(bus.take_dispatch("one", "ticket"))
    assert not bus._memory


def test_duplicate_cannot_cancel_or_save_over_owner(bus, monkeypatch):
    from backend.api import run_events
    from backend.mq import worker

    monkeypatch.setattr("backend.mq.bus._bus", bus)
    saved, jobs = [], []
    monkeypatch.setattr("backend.observability.save_run", saved.append)

    async def dispatch(run_id, state):
        jobs.append(state)
        return "task"

    monkeypatch.setattr(run_events, "dispatch_run", dispatch)

    async def check():
        result = await run_events.create_run(run_events.AsyncRunRequest(message="test"))
        job, = jobs
        assert result["cancel_token"] not in str(job)
        assert job["_dispatch_id"] not in str(result)
        assert await bus.request_cancel(result["run_id"], result["cancel_token"])
        first, second = await asyncio.gather(worker.run_in_worker(job), worker.run_in_worker(job))
        assert {first["terminal"], second["terminal"]} == {"cancelled", "duplicate"}
        assert len(saved) == 1 and job["_dispatch_id"] not in str(saved)
        assert await bus.status(result["run_id"]) == "cancelled"

    asyncio.run(check())


def test_invalid_envelope_and_mismatched_storage_are_rejected(bus, monkeypatch):
    from backend.mq import celery_app, worker

    monkeypatch.setattr("backend.mq.bus._bus", bus)
    with pytest.raises(ValueError):
        celery_app.execute_run.run("one", {"run_id": "other", "_dispatch_id": "test"})
    with pytest.raises(ValueError):
        celery_app.execute_run.run("one", {"run_id": "one"})
    with pytest.raises(RuntimeError, match="storage"):
        asyncio.run(worker.run_in_worker(dict(run_id="one", _dispatch_id="test", _dispatch_backend="redis")))
    assert asyncio.run(bus.status("one")) == "unknown"


def test_lost_publish_ack_does_not_block_loop_or_repeat_work(bus, monkeypatch):
    import threading
    import backend.mq.celery_app as celery
    from backend.mq import dispatch, worker

    monkeypatch.setenv("MQ_BACKEND", "celery")
    monkeypatch.setattr(dispatch, "_shared_bus_available", lambda: True)
    monkeypatch.setattr("backend.mq.bus._bus", bus)
    accepted, calls, traces = [], [], []
    monkeypatch.setattr("backend.observability.save_run", traces.append)

    def publish(run_id, payload):
        accepted.append((threading.get_ident(), dict(payload)))
        raise TimeoutError("ack lost")

    async def drive(payload, bus, run_id, trace):
        calls.append(payload)
        await bus.mark(run_id, "done")
        return {"terminal": "graph"}

    monkeypatch.setattr(celery.execute_run, "delay", publish)
    monkeypatch.setattr(worker, "_drive", drive)

    async def check():
        _, ticket = await bus.prepare_run("one")
        job = dict(run_id="one", _dispatch_id=ticket, _dispatch_backend="redis")
        # Both consumers share this in-process stand-in for the Redis bus.
        monkeypatch.setattr(RunEventBus, "backend", property(lambda self: "redis"))
        assert await dispatch.dispatch_run("one", job) is None
        (publisher_thread, delivered), = accepted
        assert publisher_thread != threading.get_ident()
        results = await asyncio.gather(worker.run_in_worker(job), worker.run_in_worker(delivered))
        assert {r["terminal"] for r in results} == {"graph", "duplicate"}
        assert calls == [{"run_id": "one"}]
        assert len(traces) == 1 and await bus.status("one") == "done"

    asyncio.run(check())
