"""At-most-once admission for run starts. Resuming an approval stays inside its claim."""
from __future__ import annotations

import sqlite3
from collections import OrderedDict
from contextlib import closing
from threading import Lock

from backend.agents.checkpoint import checkpoint_backend, checkpoint_path

_memory = OrderedDict()
_lock = Lock()


class RunClaim:
    def __init__(self, run_id):
        self.run_id = run_id
        self.path = checkpoint_path() if checkpoint_backend() == "sqlite" else None

    def claim(self):
        """Return the previous state on redelivery. Only the first insert may dispatch."""
        if self.path is None:
            with _lock:
                previous = _memory.get(self.run_id)
                if previous is None:
                    _memory[self.run_id] = "started"
                return previous

        self.path.parent.mkdir(exist_ok=True, parents=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS run_claims (
                run_id TEXT PRIMARY KEY, status TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
            inserted = db.execute(
                "INSERT OR IGNORE INTO run_claims(run_id,status) VALUES (?, 'started')",
                (self.run_id,),
            )
            if inserted.rowcount:
                return None
            return db.execute("SELECT status FROM run_claims WHERE run_id=?",
                              (self.run_id,)).fetchone()[0]

    def finish(self, status):
        if self.path is None:
            with _lock:
                _memory[self.run_id] = status
                _memory.move_to_end(self.run_id)
                for key in list(_memory):
                    if len(_memory) <= 1024:
                        break
                    if _memory[key] != "started":
                        del _memory[key]
            return
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("UPDATE run_claims SET status=?, updated_at=CURRENT_TIMESTAMP WHERE run_id=?",
                       (status, self.run_id))


def refused_state(state, previous):
    from backend.safety import get_audit_log

    run_id = state["run_id"]
    reason = {
        "started": "该运行仍在执行或上次异常中断，未确认的请求已禁止重放。",
        "completed": "该运行已经执行完毕，已忽略重复投递。",
        "cancelled": "该运行已取消，已停止重复投递。",
        "failed": "该运行曾执行失败，无法确认副作用，已停止重放。",
    }.get(previous, "无法确认运行状态，已阻止重复执行。")
    get_audit_log().record("run.replay_blocked", run_id=run_id, stage="run",
                           decision="block", message=reason, details={"previous": previous})
    return {"run_id": run_id, "_duplicate_run": True, "_stopped_reason": reason,
            "final_response": reason}
