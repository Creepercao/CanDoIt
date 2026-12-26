"""Asynchronous A2A task execution backed by a local SQLite ledger."""
import asyncio
import logging
import sqlite3

from .ledger import ACTIVE
from .tasks import RpcError, answer, artifacts

logger = logging.getLogger(__name__)


async def _call(fn, *args):
    try:
        return await asyncio.to_thread(fn, *args)
    except sqlite3.Error as exc:
        raise RpcError(-32603, "Task storage unavailable") from exc


class SharedTaskStore:
    def __init__(self, ledger, handler=answer, *, poll=0.2):
        self.ledger = ledger
        self.handler = handler
        self.poll = poll
        self.jobs = set()

    async def get_task(self, task_id):
        return await _call(self.ledger.get, task_id)

    async def cancel_task(self, task_id):
        return await _call(self.ledger.finish, task_id, "TASK_STATE_CANCELED")

    def _spawn(self, coro):
        job = asyncio.create_task(coro)
        self.jobs.add(job)
        job.add_done_callback(self.jobs.discard)
        return job

    async def _admit(self, message_id, text, context_id):
        snapshot, owner = await _call(self.ledger.reserve, message_id, text, context_id)
        if owner:
            self._spawn(self._run(snapshot["id"], text))
        return snapshot

    async def send_message(self, message_id, text, context_id, *, immediate):
        # A disconnect during the SQLite transaction must not orphan the reservation.
        admission = self._spawn(self._admit(message_id, text, context_id))
        snapshot = await asyncio.shield(admission)
        while not immediate and snapshot["status"]["state"] in ACTIVE:
            await asyncio.sleep(self.poll)
            snapshot = await self.get_task(snapshot["id"])
        return snapshot

    async def _run(self, task_id, text):
        work = None
        try:
            if not await _call(self.ledger.start, task_id):
                return
            work = asyncio.create_task(self.handler(text))
            while not work.done():
                done, _ = await asyncio.wait({work}, timeout=self.poll)
                if not done:
                    snapshot = await self.get_task(task_id)
                    if snapshot["status"]["state"] not in ACTIVE:
                        return
            result = artifacts(work.result())
            await _call(self.ledger.finish, task_id, "TASK_STATE_COMPLETED", result)
        except (Exception, asyncio.CancelledError):
            # A prior cancellation or deadline always wins over this write.
            try:
                await _call(self.ledger.finish, task_id, "TASK_STATE_FAILED")
            except RpcError:
                logger.warning("Could not finalize A2A task %s", task_id)
        finally:
            if work is not None:
                work.cancel()
                await asyncio.gather(work, return_exceptions=True)

    async def close(self):
        jobs = list(self.jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
