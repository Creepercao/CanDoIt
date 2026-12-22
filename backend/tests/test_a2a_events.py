import asyncio
import json

import pytest

from backend.agents.a2a import AgentCard, LocalBus, LocalCallError, Task, events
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


def test_retries_conflicts_and_timeout_match_spans(stream):
    async def handle(request):
        if request.task.id == "slow":
            await asyncio.sleep(1)
        return {"text": "private result"}

    async def run():
        cards = {k: AgentCard(k, k, k, k + "_results") for k in ("a", "b")}
        with track_run("r") as trace:
            async with LocalBus("r", cards, handle) as bus:
                with bus.bind("a", "root") as ctx:
                    for _ in range(2):
                        await ctx.ask("b", "private prompt", request_id="repeat")
                    with pytest.raises(LocalCallError):
                        await ctx.ask("b", "other", request_id="repeat")
                    with pytest.raises(asyncio.TimeoutError):
                        await ctx.ask("b", "wait", request_id="slow", timeout=0.03)
                    await ctx.send("b", "notify")
                    await ctx.delegate("b", Task("delegate"))
                    await ctx.request_revision("b", Task("revise"))
        history = trace.extra["collaboration_events"]
        assert "private" not in str(history)
        assert len({e["event_id"] for e in history}) == len(history)
        assert sum(e["phase"] == "received" for e in history) == 5
        ends = [e for e in history if "duration_ms" in e]
        assert [e["phase"] for e in ends] == [
            "reply", "reply", "blocked", "timeout", "delivered", "reply", "reply"]
        assert ends[0]["reply_id"] == ends[1]["reply_id"]
        assert ends[2]["reason"] == "conflict"
        assert len(trace.chain.find("a2a")) == len(ends)
        for event, span in zip(ends, trace.chain.find("a2a")):
            assert event["span_id"] == span.span_id
            assert event["duration_ms"] == round(span.duration * 1000)
            assert event["parent_task_id"] == "root"
    asyncio.run(run())


def test_chat_forwards_collaboration(monkeypatch):
    from backend.api import chat

    data = {"run_id": "r", "phase": "round", "tokens": 23}

    async def scripted(*args):
        yield {"event": "a2a", "data": data}

    monkeypatch.setattr(chat, "run_agent_loop_stream", scripted)

    async def run():
        with track_run("r") as trace:
            frames = chat._stream_chat_inner(chat.ChatRequest(message="hi"), {"run_id": "r"}, trace)
            try:
                await anext(frames)
                frame = await anext(frames)
                assert "event: a2a" in frame
                assert json.loads(frame.split("data:", 1)[1]) == data
            finally:
                await frames.aclose()
    asyncio.run(run())
