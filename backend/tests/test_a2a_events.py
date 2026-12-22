import asyncio

import pytest

from backend.agents.a2a import Task, events
from backend.agents.a2a.models import Message
from backend.mq import RunEventBus
from backend.observability import track_run


@pytest.fixture
def stream(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    stream = RunEventBus()
    monkeypatch.setattr(events, "get_event_bus", lambda: stream)
    return stream


def test_redacted_replay_and_resume(stream):
    async def run():
        log = events.CollaborationEvents("r")
        secret = "sk-" + "a" * 36
        req = Message("r", "a", "b", "root", Task("private prompt", id=secret), "ask")
        with track_run("r") as trace:
            for phase in ("requested", "received", "timeout"):
                log.delivery(req, "span", phase)
            await log.flush()
        await stream.mark("r", "done")
        items = [e async for e in stream.stream("r") if e["event"] == "a2a"]
        rest = [e async for e in stream.stream("r", last_id=items[0]["id"]) if e["event"] == "a2a"]
        assert len(items) == 3 and rest == items[1:]
        assert [e["data"] for e in items] == trace.to_dict()["collaboration_events"]
        assert secret not in str(items) and "private prompt" not in str(items)
    asyncio.run(run())


def test_history_is_bounded_and_scoped(stream, monkeypatch):
    monkeypatch.setattr(events, "HISTORY_LIMIT", 1)

    async def run():
        log = events.CollaborationEvents("r")
        row = dict(round=1, duration_ms=2, request="private prompt")
        with track_run("other") as other:
            log.decision("a", "root", row)
        with track_run("r") as trace:
            log.decision("a", "root", row)
            log.decision("a", "root", row)
            await log.flush()
        assert "collaboration_events" not in other.extra
        assert trace.extra["collaboration_truncated"]
        item, = trace.extra["collaboration_events"]
        assert item["tokens"] is None and "request" not in item
    asyncio.run(run())
