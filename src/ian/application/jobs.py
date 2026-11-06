"""Long-running asks (deep research, slow image/video generation) as background jobs.

An MCP tool call that takes many minutes is cut off by most clients, so the agent gets a
`job_id` immediately and polls `ian_job`. Jobs run inside the process that started them
(each agent's `ian mcp`); the record stores that process id so a job whose process died is
reported as `interrupted` instead of "running" forever.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import time
import uuid
from contextlib import closing
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from ian.domain.errors import IanError
from ian.domain.models import AskRequest, AskResult

_SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, prompt TEXT NOT NULL, options TEXT NOT NULL,
  status TEXT NOT NULL, result TEXT, error TEXT, pid INTEGER NOT NULL,
  created_at REAL NOT NULL, updated_at REAL NOT NULL
);
"""


@dataclass(slots=True)
class Job:
    id: str
    provider: str
    prompt: str
    options: dict[str, Any]
    status: str  # running | done | failed | cancelled | interrupted
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    pid: int = 0
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)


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


class JobStore:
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


def result_to_dict(r: AskResult) -> dict[str, Any]:
    d = asdict(r)
    d["rung"] = r.rung.value
    d["artifacts"] = [{"kind": a.kind, "path": str(a.path) if a.path else None, "url": a.url,
                       "mime": a.mime} for a in r.artifacts]
    return d


class JobRunner:
    """Starts asks in the background of the current process and records their outcome."""

    def __init__(self, store: JobStore, ask: Any):
        self.store, self._ask = store, ask
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def start(self, request: AskRequest) -> Job:
        job = Job(id=f"job_{uuid.uuid4().hex[:12]}", provider=request.provider,
                  prompt=request.prompt[:500], options={k: list(v) if isinstance(v, tuple)
                                                         else v
                                                         for k, v in request.options().items()},
                  status="running", pid=os.getpid())
        self.store.save(job)
        self._tasks[job.id] = asyncio.create_task(self._run(job, request))
        return job

    async def _run(self, job: Job, request: AskRequest) -> None:
        try:
            job.result = result_to_dict(await self._ask(request))
            job.status = "done"
        except asyncio.CancelledError:
            job.status = "cancelled"
            raise
        except IanError as exc:
            job.status, job.error = "failed", exc.to_dict()
        except Exception as exc:  # recorded, never lost
            job.status, job.error = "failed", {"code": "internal",
                                               "message": f"{type(exc).__name__}: {exc}"}
        finally:
            self.store.save(job)
            self._tasks.pop(job.id, None)

    def cancel(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is None:
            return False
        task.cancel()
        return True
