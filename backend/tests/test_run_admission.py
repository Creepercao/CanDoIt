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
