"""SQLite job store (shares the IAN database file)."""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from ian.application.jobs import Job

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, prompt TEXT NOT NULL, options TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, error TEXT, pid INTEGER NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
"""


def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    try:
        import psutil  # type: ignore[import-not-found]

        return psutil.pid_exists(pid)
    except ImportError:
        if os.name == "nt":
            import ctypes

            handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            ctypes.windll.kernel32.CloseHandle(handle)
            return True
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False


class SqliteJobStore:
    def __init__(self, db: Path):
        self.db = db
        with closing(sqlite3.connect(db)) as c:
            c.executescript(_SCHEMA)

    def save(self, job: Job) -> None:
        job.updated_at = time.time()
        with closing(sqlite3.connect(self.db, timeout=10)) as c, c:
            c.execute("INSERT OR REPLACE INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?)",
                      (job.id, job.provider, job.prompt, json.dumps(job.options),
                       job.status, json.dumps(job.result) if job.result else None,
                       json.dumps(job.error) if job.error else None, job.pid,
                       job.created_at, job.updated_at))

    def get(self, job_id: str) -> Job | None:
        with closing(sqlite3.connect(self.db, timeout=10)) as c:
            row = c.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        job = Job(row[0], row[1], row[2], json.loads(row[3]), row[4],
                  json.loads(row[5]) if row[5] else None, json.loads(row[6]) if row[6] else None,
                  row[7], row[8], row[9])
        if job.status == "running" and not _pid_alive(job.pid):
            job.status = "interrupted"
            job.error = {"code": "interrupted", "message": "The IAN process running this job "
                         "ended before it finished.", "hint": "Start it again."}
            self.save(job)
        return job

    def recent(self, limit: int = 20) -> list[Job]:
        with closing(sqlite3.connect(self.db, timeout=10)) as c:
            ids = [r[0] for r in c.execute(
                "SELECT id FROM jobs ORDER BY updated_at DESC LIMIT ?", (limit,))]
        return [j for i in ids if (j := self.get(i))]


