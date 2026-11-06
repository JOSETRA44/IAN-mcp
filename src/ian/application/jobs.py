"""Long-running asks (deep research, slow image/video generation) as background jobs.

An MCP tool call that takes many minutes is cut off by most clients, so the agent gets a
`job_id` immediately and polls `ian_job`. Jobs run inside the process that started them
(each agent's `ian mcp`); the record stores that process id so a job whose process died is
reported as `interrupted` instead of "running" forever.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from ian.domain.errors import IanError
from ian.domain.models import AskRequest, AskResult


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


class JobRepo(Protocol):
    def save(self, job: Job) -> None: ...
    def get(self, job_id: str) -> Job | None: ...
    def recent(self, limit: int = 20) -> list[Job]: ...


def result_to_dict(r: AskResult) -> dict[str, Any]:
    d = asdict(r)
    d["rung"] = r.rung.value
    d["artifacts"] = [{"kind": a.kind, "path": str(a.path) if a.path else None, "url": a.url,
                       "mime": a.mime} for a in r.artifacts]
    return d


class JobRunner:
    """Starts asks in the background of the current process and records their outcome."""

    def __init__(self, store: JobRepo, ask: Any):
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
