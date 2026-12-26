"""Verify that no in-process cache or event is needed to control a task."""
import asyncio
from multiprocessing import get_context

from backend.interop.ledger import Ledger
from backend.interop.shared import SharedTaskStore


def _owner(path, pipe):
    async def run():
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def handle(text):
            if text == "first":
                return "durable result"
            started.set()
            try:
                await asyncio.sleep(30)
            finally:
                stopped.set()

        store = SharedTaskStore(Ledger(path, "peer"), handle, poll=0.05)
        try:
            finished = await store.send_message("one", "first", "", immediate=False)
            waiting = await store.send_message("two", "second", "", immediate=True)
            await asyncio.wait_for(started.wait(), 5)
            pipe.send((finished, waiting))
            await asyncio.wait_for(stopped.wait(), 15)
            pipe.send(await store.get_task(waiting["id"]))
        finally:
            await store.close()
            pipe.close()

    asyncio.run(run())


def test_process_can_query_replay_and_cancel_another_owners_tasks(tmp_path):
    path = tmp_path / "shared.sqlite"
    ctx = get_context("spawn")
    reader, writer = ctx.Pipe(duplex=False)
    process = ctx.Process(target=_owner, args=(path, writer))
    process.start()
    writer.close()

    async def unexpected(text):
        raise AssertionError("Duplicate delivery started a new handler")

    async def check(finished, waiting):
        peer = SharedTaskStore(Ledger(path, "peer"), unexpected)
        try:
            assert await peer.get_task(finished["id"]) == finished
            assert await peer.send_message("two", "second", "", immediate=True) == {
                **waiting, "status": {"state": "TASK_STATE_WORKING"},
            }
            return await peer.cancel_task(waiting["id"])
        finally:
            await peer.close()

    try:
        assert reader.poll(20), "Owner did not publish tasks"
        finished, waiting = reader.recv()
        canceled = asyncio.run(check(finished, waiting))
        assert canceled["status"]["state"] == "TASK_STATE_CANCELED"
        assert reader.poll(10), "Owner did not observe cancellation"
        assert reader.recv() == canceled
        process.join(10)
        assert process.exitcode == 0
        reopened = Ledger(path, "peer")
        assert reopened.reserve("one", "first") == (finished, False)
        assert reopened.get(waiting["id"]) == canceled
    finally:
        reader.close()
        if process.is_alive():
            process.terminate()
            process.join(5)
