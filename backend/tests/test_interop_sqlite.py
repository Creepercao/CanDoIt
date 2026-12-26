import asyncio
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.interop.ledger import Ledger
from backend.interop.shared import SharedTaskStore
from backend.interop.tasks import RpcError


def test_competing_connections_keep_one_owner_and_stable_result(tmp_path):
    path = tmp_path / "shared.sqlite"
    stores = [Ledger(path, "first", limit=1) for _ in range(8)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(lambda db: db.reserve("m", "private question"), stores))
    assert sum(created for _, created in results) == 1
    task, _ = results[0]
    assert all(item == task for item, _ in results)
    key = task["id"]
    assert stores[0].start(key)
    assert not stores[1].start(key)
    with pytest.raises(RpcError, match="already used"):
        stores[1].reserve("m", "private question", "different")
    with pytest.raises(RpcError, match="capacity"):
        stores[2].reserve("more", "other")
    saved = stores[3].finish(key, "TASK_STATE_COMPLETED", [{"artifactId": "result"}])
    assert Ledger(path, "first").get(key) == saved
    assert stores[0].reserve("m", "private question") == (saved, False)
    assert b"private question" not in path.read_bytes()


def test_cancel_is_scoped_and_wins_over_late_completion(tmp_path):
    path = tmp_path / "shared.sqlite"
    owner, remote, other = (Ledger(path, p) for p in ("one", "one", "two"))
    task, _ = owner.reserve("id", "query")
    key = task["id"]
    assert other.reserve("id", "another question")[1]
    for action in (other.get, lambda k: other.finish(k, "TASK_STATE_CANCELED")):
        with pytest.raises(RpcError, match="not found"):
            action(key)
    canceled = remote.finish(key, "TASK_STATE_CANCELED")
    assert not owner.start(key)
    assert owner.finish(key, "TASK_STATE_COMPLETED", [{"text": "late"}]) == canceled
    with pytest.raises(RpcError, match="not cancelable"):
        remote.finish(key, "TASK_STATE_CANCELED")


def test_abandoned_task_fails_then_expires(tmp_path):
    now = 10
    store = Ledger(tmp_path / "jobs.sqlite", "one", timeout=3, retention=5, clock=lambda: now)
    task, _ = store.reserve("id", "text")
    now = 13
    assert store.get(task["id"])["status"]["state"] == "TASK_STATE_FAILED"
    assert store.reserve("id", "text")[1] is False
    assert not store.start(task["id"])
    now = 18
    with pytest.raises(RpcError, match="not found"):
        store.get(task["id"])
    assert store.reserve("id", "text")[1]


def test_blocking_duplicate_observes_remote_cancellation(tmp_path):
    async def check():
        started, stopped = asyncio.Event(), asyncio.Event()

        async def handler(text):
            assert not started.is_set()
            started.set()
            try:
                await asyncio.sleep(20)
            finally:
                stopped.set()

        path = tmp_path / "shared.sqlite"
        owner, peer = [SharedTaskStore(Ledger(path, "one"), handler, poll=0.01) for _ in range(2)]
        task = await owner.send_message("m", "q", "", immediate=True)
        await asyncio.wait_for(started.wait(), 2)
        duplicate = asyncio.create_task(peer.send_message("m", "q", "", immediate=False))
        await asyncio.sleep(0.05)
        assert not duplicate.done()
        canceled = await peer.cancel_task(task["id"])
        assert await asyncio.wait_for(duplicate, 2) == canceled
        await asyncio.wait_for(stopped.wait(), 2)
        assert await owner.get_task(task["id"]) == canceled
        await owner.close()
        await peer.close()

    asyncio.run(check())


def test_caller_disconnect_does_not_stop_the_job(tmp_path):
    async def check():
        started, release = asyncio.Event(), asyncio.Event()

        async def handler(text):
            started.set()
            await release.wait()
            return "answer"

        store = SharedTaskStore(Ledger(tmp_path / "tasks.sqlite", "one"), handler, poll=0.01)
        caller = asyncio.create_task(store.send_message("m", "q", "", immediate=False))
        await asyncio.wait_for(started.wait(), 2)
        caller.cancel()
        with pytest.raises(asyncio.CancelledError):
            await caller
        release.set()
        result = await store.send_message("m", "q", "", immediate=False)
        assert result["artifacts"][0]["parts"] == [{"text": "answer"}]
        await store.close()

    asyncio.run(check())
