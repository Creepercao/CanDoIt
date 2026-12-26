from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.interop.ledger import Ledger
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
