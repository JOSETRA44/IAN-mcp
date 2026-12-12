"""Long-running asks (deep research, slow image/video generation) as background jobs.

An MCP tool call that takes many minutes is cut off by most clients, so the agent gets a
`job_id` immediately and polls `ian_job`. With a spawner (the MCP server), each job runs
in its own detached `ian worker` process, so it outlives the agent session that started it
(deep research takes many minutes); without one (tests) it runs in this process. The
record stores the running process id: a job whose process died is reported as
`interrupted`, and cancelling a worker's job ends that worker.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import signal
import time
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ian.domain.errors import IanError
from ian.domain.models import AskRequest, AskResult, Attachment, Trace
from ian.domain.redaction import redact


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
    # True when `pid` is a dedicated `ian worker` that runs only this job. Otherwise `pid` is
    # the process that started it (IAN_TASKS_INPROCESS=1): an agent's `ian mcp` or the UI,
    # which must never be signalled from another process.
    worker: bool = False


class JobRepo(Protocol):
    def save(self, job: Job) -> None: ...
    def get(self, job_id: str) -> Job | None: ...
    def recent(self, limit: int = 20) -> list[Job]: ...


class OrderRepo(Protocol):
    def save_orders(self, orders: list[dict]) -> None: ...
    def delete_orders(self, ids: list[str]) -> None: ...


def request_to_dict(r: AskRequest) -> dict[str, Any]:
    return {"provider": r.provider, "prompt": r.prompt, "account": r.account,
            "conversation_id": r.conversation_id, "files": [str(f.path) for f in r.files],
            "model": r.model, "reasoning": r.reasoning, "tools": list(r.tools),
            "assistant": r.assistant, "project": r.project, "fresh": r.fresh,
            # Without the trace, a worker records the turn as a plain `cli` ask and the
            # metrics/turn log lose which interface (and task) started it.
            "trace": asdict(r.trace) if r.trace else None}


def request_from_dict(d: dict[str, Any]) -> AskRequest:
    return AskRequest(provider=d["provider"], prompt=d["prompt"], account=d["account"],
                      conversation_id=d.get("conversation_id"),
                      files=tuple(Attachment(Path(f)) for f in d.get("files") or ()),
                      model=d.get("model"), reasoning=d.get("reasoning"),
                      tools=tuple(d.get("tools") or ()), assistant=d.get("assistant"),
                      project=d.get("project"), fresh=bool(d.get("fresh")),
                      trace=Trace(**d["trace"]) if d.get("trace") else None)


def result_to_dict(r: AskResult) -> dict[str, Any]:
    d = asdict(r)
    d["rung"] = r.rung.value
    d["artifacts"] = [{"kind": a.kind, "path": str(a.path) if a.path else None, "url": a.url,
                       "mime": a.mime} for a in r.artifacts]
    return d


class JobRunner:
    """Starts asks in the background of the current process and records their outcome."""

    def __init__(self, store: JobRepo, ask: Any,
                 spawner: Callable[[list[str]], int] | None = None,
                 orders: OrderRepo | None = None):
        self.store, self._ask = store, ask
        self.spawner, self.orders = spawner, orders
        self._tasks: dict[str, asyncio.Task[None]] = {}

    def start(self, request: AskRequest) -> Job:
        job = Job(id=f"job_{uuid.uuid4().hex[:12]}", provider=request.provider,
                  prompt=request.prompt[:500], options={k: list(v) if isinstance(v, tuple)
                                                         else v
                                                         for k, v in request.options().items()},
                  status="running", pid=os.getpid())
        if self.spawner is not None and self.orders is not None:
            order = {"id": f"ord_{uuid.uuid4().hex[:10]}", "kind": "job", "task_id": job.id,
                     "job_id": job.id, "request": request_to_dict(request)}
            self.store.save(job)
            self.orders.save_orders([order])
            job.pid, job.worker = self.spawner([order["id"]]), True
            self.store.save(job)
            return job
        self.store.save(job)
        self._tasks[job.id] = asyncio.create_task(self._run(job, request))
        return job

    async def run_orders(self, orders: list[dict[str, Any]]) -> None:
        """Worker entry point for job orders."""
        async def one(o: dict[str, Any]) -> None:
            job = self.store.get(o["job_id"])
            if job is None or job.status != "running":
                return
            job.pid, job.worker = os.getpid(), True
            self.store.save(job)
            await self._run(job, request_from_dict(o["request"]))
        try:
            await asyncio.gather(*(one(o) for o in orders))
        finally:
            if self.orders is not None:
                self.orders.delete_orders([o["id"] for o in orders])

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
                                               "message": redact(f"{type(exc).__name__}: {exc}")}
        finally:
            self.store.save(job)
            self._tasks.pop(job.id, None)

    def cancel(self, job_id: str) -> bool:
        task = self._tasks.get(job_id)
        if task is not None:
            task.cancel()
            return True
        job = self.store.get(job_id)  # running in a worker: that worker runs only this job
        if (job is None or job.status != "running" or not job.worker or not job.pid
                or job.pid == os.getpid()):
            return False  # a job running inside another agent's process cannot be reached
        with contextlib.suppress(OSError):  # already gone: recorded as cancelled anyway
            os.kill(job.pid, signal.SIGTERM)
        job.status, job.updated_at = "cancelled", time.time()
        self.store.save(job)
        return True
