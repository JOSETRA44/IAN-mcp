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
  created_at REAL NOT NULL, updated_at REAL NOT NULL, worker INTEGER NOT NULL DEFAULT 0
);
"""
_COLUMNS = ("id, provider, prompt, options, status, result, error, pid, created_at, "
            "updated_at, worker")


def _reaped_child(pid: int) -> bool:
    """POSIX: True if `pid` is a child of this process that has exited (now reaped).

    Workers are children of the MCP/UI process that spawned them. One that dies before
    writing its result (OOM, kill -9) stays a zombie until reaped, and a zombie still
    "exists" for kill(pid, 0) and psutil, so its job would read `running` forever.
    """
    if os.name == "nt":
        return False
    try:
        done, _ = os.waitpid(pid, os.WNOHANG)
    except ChildProcessError:  # not our child: someone else reaps it
        return False
    return done == pid


def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if _reaped_child(pid):
        return False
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
        with closing(sqlite3.connect(db)) as c, c:
            c.executescript(_SCHEMA)
            if "worker" not in {r[1] for r in c.execute("PRAGMA table_info(jobs)")}:
                c.execute("ALTER TABLE jobs ADD COLUMN worker INTEGER NOT NULL DEFAULT 0")

    def save(self, job: Job) -> None:
        job.updated_at = time.time()
        with closing(sqlite3.connect(self.db, timeout=10)) as c, c:
            c.execute(f"INSERT OR REPLACE INTO jobs ({_COLUMNS}) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      (job.id, job.provider, job.prompt, json.dumps(job.options),
                       job.status, json.dumps(job.result) if job.result else None,
                       json.dumps(job.error) if job.error else None, job.pid,
                       job.created_at, job.updated_at, int(job.worker)))

    def get(self, job_id: str) -> Job | None:
        with closing(sqlite3.connect(self.db, timeout=10)) as c:
            row = c.execute(f"SELECT {_COLUMNS} FROM jobs WHERE id=?", (job_id,)).fetchone()
        if not row:
            return None
        job = Job(row[0], row[1], row[2], json.loads(row[3]), row[4],
                  json.loads(row[5]) if row[5] else None, json.loads(row[6]) if row[6] else None,
                  row[7], row[8], row[9], bool(row[10]))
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


