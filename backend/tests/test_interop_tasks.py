import asyncio

import pytest

from backend.interop.tasks import RpcError, TaskStore


def test_policy_uses_published_rules_without_exposing_orders(tmp_path, monkeypatch):
    from backend.customer_service import SupportStore

    store = SupportStore(tmp_path / "rules.sqlite")
    monkeypatch.setattr("backend.api.customer_service.get_store", lambda: store)

    async def check():
        tasks = TaskStore()
        entry = tasks.submit("q", "舒缓面霜多少克？", "ctx")
        assert tasks.submit("q", "舒缓面霜多少克？", "ctx") is entry
        with pytest.raises(RpcError, match="already used"):
            tasks.submit("q", "替换")
        await entry.job
        assert entry.task["contextId"] == "ctx"
        assert "50 克" in entry.task["artifacts"][0]["parts"][0]["text"]
        other = tasks.submit("order", "DEMO-1001 物流")
        await other.job
        assert "DEMO-" not in str(other.task)
        with pytest.raises(RpcError, match="not cancelable"):
            tasks.cancel(entry.task["id"])

    asyncio.run(check())


def test_cancellation_timeout_capacity_and_expiry():
    async def slow(text):
        await asyncio.sleep(10)

    async def check():
        tasks = TaskStore(slow, timeout=0.01, limit=1)
        entry = tasks.submit("q", "one")
        with pytest.raises(RpcError, match="capacity"):
            tasks.submit("r", "two")
        assert tasks.cancel(entry.task["id"])["status"]["state"] == "TASK_STATE_CANCELED"
        entry.expires = 0
        with pytest.raises(RpcError, match="not found"):
            tasks.get(entry.task["id"])
        failed = tasks.submit("q", "new")
        await failed.job
        assert failed.task["status"]["state"] == "TASK_STATE_FAILED"
        await tasks.close()

    asyncio.run(check())
