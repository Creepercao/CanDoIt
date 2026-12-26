"""Process-shared A2A task snapshots. Only reserve() can grant execution."""
import hashlib
import json
import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .tasks import RpcError

ACTIVE = ("TASK_STATE_SUBMITTED", "TASK_STATE_WORKING")


class Ledger:
    def __init__(self, path, peer, *, timeout=15, retention=900, limit=256, clock=time.time):
        self.path = Path(path)
        self.peer = peer
        self.timeout = timeout
        self.retention = retention
        self.limit = limit
        self.clock = clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS a2a_tasks (
                    id TEXT PRIMARY KEY, peer TEXT NOT NULL, message_id TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, context_id TEXT NOT NULL,
                    state TEXT NOT NULL, deadline REAL NOT NULL, expires REAL NOT NULL,
                    artifacts TEXT, UNIQUE(peer, message_id)
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS a2a_expiry ON a2a_tasks(expires)")

    @contextmanager
    def _connect(self, *, write=False):
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _snapshot(self, row):
        now = self.clock()
        if not row or row["expires"] <= now:
            raise RpcError(-32001, "Task not found")
        state = row["state"]
        # An owner that died cannot renew or replay an abandoned request.
        if state in ACTIVE and row["deadline"] <= now:
            state = "TASK_STATE_FAILED"
        task = {"id": row["id"], "contextId": row["context_id"], "status": {"state": state}}
        if row["artifacts"]:
            task["artifacts"] = json.loads(row["artifacts"])
        return task

    def reserve(self, message_id, text, context_id=""):
        fingerprint = hashlib.sha256(json.dumps([text, context_id]).encode()).hexdigest()
        with self._connect(write=True) as db:
            db.execute("DELETE FROM a2a_tasks WHERE expires <= ?", (self.clock(),))
            row = db.execute("SELECT * FROM a2a_tasks WHERE peer=? AND message_id=?",
                             (self.peer, message_id)).fetchone()
            if row:
                if row["fingerprint"] != fingerprint:
                    raise RpcError(-32602, "messageId already used")
                return self._snapshot(row), False
            count = db.execute("SELECT COUNT(*) FROM a2a_tasks WHERE peer=?", (self.peer,)).fetchone()[0]
            if count >= self.limit:
                raise RpcError(-32000, "Task capacity reached")
            task_id, context = uuid4().hex, context_id or uuid4().hex
            deadline = self.clock() + self.timeout
            db.execute("""INSERT INTO a2a_tasks
                          (id,peer,message_id,fingerprint,context_id,state,deadline,expires)
                          VALUES (?,?,?,?,?,?,?,?)""",
                       (task_id, self.peer, message_id, fingerprint, context, ACTIVE[0],
                        deadline, deadline + self.retention))
            return {"id": task_id, "contextId": context, "status": {"state": ACTIVE[0]}}, True

    def _read(self, db, task_id):
        return self._snapshot(db.execute("SELECT * FROM a2a_tasks WHERE peer=? AND id=?",
                                         (self.peer, task_id)).fetchone())

    def get(self, task_id):
        with self._connect() as db:
            return self._read(db, task_id)

    def start(self, task_id):
        with self._connect(write=True) as db:
            changed = db.execute("""UPDATE a2a_tasks SET state=? WHERE peer=? AND id=?
                                    AND state=? AND deadline>?""",
                                 (ACTIVE[1], self.peer, task_id, ACTIVE[0], self.clock()))
            return changed.rowcount == 1

    def finish(self, task_id, state, artifacts=None):
        if state not in ("TASK_STATE_CANCELED", "TASK_STATE_FAILED", "TASK_STATE_COMPLETED"):
            raise ValueError("Expected a terminal state")
        with self._connect(write=True) as db:
            now = self.clock()
            changed = db.execute("""UPDATE a2a_tasks SET state=?, artifacts=?, expires=?
                                    WHERE peer=? AND id=? AND state IN (?,?) AND deadline>?""",
                                 (state, json.dumps(artifacts) if artifacts else None,
                                  now + self.retention, self.peer, task_id, *ACTIVE, now))
            if not changed.rowcount and state == "TASK_STATE_CANCELED":
                self._read(db, task_id)  # Distinguish unknown from already terminal.
                raise RpcError(-32002, "Task not cancelable")
            return self._read(db, task_id)
