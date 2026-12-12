"""Collaborative tasks: one brief, several AIs with different approaches, persistent.

A Task belongs to a Workspace. Each Assignment is one provider working with a given
approach in its own conversation, so the work can be continued later from the web UI, the
MCP tools or the CLI (they all use this service; none holds task logic of its own).

Actions beyond "run": continue an assignment, cross-review (each sees the others' work,
anonymised by approach, and critiques/revises in its own thread) and synthesize (one AI
compares the results). Every turn carries a Trace(task_id, assignment_id), so the turn log
explains every conversation the task produced.

Execution: every action becomes work orders (stored). With a `spawner` (the UI and MCP
processes), a detached `ian worker` process executes them, so closing the browser tab, the
UI server or the agent does not kill running work. Without one (tests, the worker itself)
they run in this process. Each assignment is written as its own row, so several workers
can update one task concurrently without losing each other's results.
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ian.application.ports import WorkspaceRepo
from ian.domain.errors import BadRequest, IanError, NotFound, NotReady
from ian.domain.models import AskRequest, Assignment, Task, Trace, Workspace
from ian.domain.redaction import redact

APPROACH_PROMPT = """You are one of several AIs working on the same task independently, each
assigned a DIFFERENT approach. The value of this exercise is the diversity of angles, so
commit to yours even where you would personally recommend something else (e.g. a devil's
advocate argues seriously against the obvious option; a critic hunts for flaws). Work
concretely, state your assumptions, and if the task's premise is wrong, say so. Answer in
the language of the task.

Your approach: {approach}

Task:
{brief}"""

REVIEW_PROMPT = """Other AIs worked on the same task with different approaches (their work
is below, labelled by approach). Critically review their work AND yours: point out concrete
errors, gaps or better ideas, without agreeing just to converge. Keep your own approach.
Then give your improved answer, in the language of the task.

{others}"""

SYNTHESIS_PROMPT = """Several AIs worked on the task below with different approaches. Compare
their results (labelled by approach). Answer in the language of the task, with these
sections, concisely:
1. Agreements  2. Disagreements and which side is better supported  3. Best elements to keep
4. Recommended combined answer  5. Open risks or questions

Task:
{brief}

{results}"""

RESULT_CHARS = 6000  # per result, when quoting results into review/synthesis prompts


@dataclass(frozen=True, slots=True)
class AssignmentSpec:
    provider: str
    approach: str = "General"
    model: str | None = None
    reasoning: str | None = None
    tools: tuple[str, ...] = ()


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _clip(text: str | None, n: int = RESULT_CHARS) -> str:
    text = text or ""
    return text if len(text) <= n else text[:n] + "\n…[truncated]"


class TaskService:
    def __init__(self, service, repo: WorkspaceRepo, context=None,
                 spawner: Callable[[list[str]], int] | None = None):
        self.svc = service  # IanService
        self.repo = repo
        self.context = context  # ContextService (optional: context_from injection)
        self.spawner = spawner  # starts a detached worker for order ids, returns its pid
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._running: set[asyncio.Task[None]] = set()

    # ---- workspaces ------------------------------------------------------------------

    def create_workspace(self, name: str, description: str = "") -> Workspace:
        ws = Workspace(_new_id("ws"), name.strip() or "Untitled", description.strip(),
                       time.time())
        self.repo.save_workspace(ws)
        return ws

    def workspaces(self) -> list[Workspace]:
        return self.repo.workspaces()

    # ---- tasks -----------------------------------------------------------------------

    def create_task(self, workspace_id: str, title: str, brief: str,
                    specs: list[AssignmentSpec],
                    context_from: tuple[str, ...] = ()) -> Task:
        if self.repo.workspace(workspace_id) is None:
            raise NotFound(f"No workspace {workspace_id}.",
                           hint="List workspaces first, or create one by name.")
        for spec in specs:
            self.svc.registry.get(spec.provider)  # UnknownProvider with the valid list
        if not specs:
            raise BadRequest("A task needs at least one assignment.",
                             hint="Give one {provider, approach} per AI that should work on it.")
        now = time.time()
        task = Task(id=_new_id("task"), workspace_id=workspace_id,
                    title=title.strip() or brief.strip()[:60], brief=brief.strip(),
                    created_at=now, updated_at=now, context_from=tuple(context_from))
        task.assignments = [Assignment(id=_new_id("asg"), task_id=task.id, provider=s.provider,
                                       approach=s.approach.strip() or "General",
                                       model=s.model, reasoning=s.reasoning,
                                       tools=tuple(s.tools)) for s in specs]
        self.repo.save_task(task)
        return task

    def get(self, task_id: str) -> Task:
        task = self.repo.task(task_id)
        if task is None:
            raise NotFound(f"No task {task_id}.", hint="List the workspace's tasks for valid ids.")
        return task

    def run(self, task_id: str, origin: str = "ui") -> Task:
        """Start every assignment that is not done (pending, failed or interrupted)."""
        task = self.get(task_id)
        return self._dispatch(task_id, [
            self._order(task.id, a.id, self._run_prompt(task, a), None, "task", origin, "run")
            for a in task.assignments if a.status not in ("done", "running")])

    def rerun(self, task_id: str, assignment_id: str, origin: str = "ui") -> Task:
        """Run ONE assignment again from scratch, in a new conversation (retry a failure,
        or regenerate an answer). Its previous exchanges stay in its history."""
        task = self.get(task_id)
        a = self._assignment(task, assignment_id)
        if a.status == "running":
            raise NotReady("This assignment is already running.",
                           hint="Wait for it to finish, then rerun if needed.")
        return self._dispatch(task_id, [self._order(task.id, a.id, self._run_prompt(task, a),
                                                    None, "task", origin, "rerun")])

    VERDICTS = ("preferred", "useful", "wrong")

    def judge(self, task_id: str, assignment_id: str, verdict: str | None,
              by: str = "ui") -> Task:
        """Record a human judgement of one result. `preferred` is exclusive per task."""
        if verdict is not None and verdict not in self.VERDICTS:
            raise BadRequest(f"Verdict must be one of {', '.join(self.VERDICTS)}.")
        task = self.get(task_id)
        target = self._assignment(task, assignment_id)
        if verdict == "preferred":
            for a in task.assignments:
                if a.verdict == "preferred" and a.id != target.id:
                    a.verdict = "useful"
                    self.repo.save_assignment(task_id, a)
        target.verdict, target.verdict_by = verdict, (by if verdict else None)
        self.repo.save_assignment(task_id, target)
        return self.get(task_id)

    def review_queue(self, limit: int = 50) -> list[dict[str, Any]]:
        """Unrated finished results across active tasks, for quick human rating."""
        return self.repo.unrated(limit)

    def archive(self, task_id: str, archived: bool = True) -> Task:
        self.get(task_id)
        self.repo.set_archived(task_id, archived)
        return self.get(task_id)

    def delete(self, task_id: str) -> None:
        task = self.get(task_id)
        if task.status == "running" or (task.synthesis or {}).get("status") == "running":
            raise NotReady("The task is still running.", hint="Wait for it, or archive it.")
        self.repo.delete_task(task_id)

    def continue_assignment(self, task_id: str, assignment_id: str, prompt: str,
                            origin: str = "ui") -> Task:
        task = self.get(task_id)
        a = self._assignment(task, assignment_id)
        if not a.conversation_id:
            raise NotReady("This assignment has no conversation yet.", hint="Run it first.")
        return self._dispatch(task_id, [self._order(task.id, a.id, prompt, a.conversation_id,
                                                    "task:continue", origin, "continue")])

    def cross_review(self, task_id: str, origin: str = "ui") -> Task:
        task = self.get(task_id)
        done = [a for a in task.assignments if a.status == "done" and a.conversation_id]
        if len(done) < 2:
            raise NotReady("Cross-review needs at least two finished assignments.",
                           hint="Wait until two or more assignments are done.")
        orders = []
        for a in done:
            others = "\n\n".join(f"### Approach: {o.approach}\n{_clip(o.result)}"
                                 for o in done if o.id != a.id)
            orders.append(self._order(task.id, a.id, REVIEW_PROMPT.format(others=others),
                                      a.conversation_id, "task:review", origin, "review"))
        return self._dispatch(task_id, orders)

    def synthesize(self, task_id: str, provider: str, origin: str = "ui") -> Task:
        task = self.get(task_id)
        done = [a for a in task.assignments if a.status == "done"]
        if not done:
            raise NotReady("Nothing to synthesize yet: no finished assignment.",
                           hint="Wait until at least one assignment is done.")
        self.svc.registry.get(provider)
        results = "\n\n".join(f"### Approach: {a.approach}\n{_clip(a.result)}" for a in done)
        prompt = SYNTHESIS_PROMPT.format(brief=task.brief, results=results)
        order = {"id": _new_id("ord"), "kind": "synthesis", "task_id": task_id,
                 "provider": provider, "prompt": prompt, "origin": origin}
        if self.spawner is None:
            pid = os.getpid()
            self._start(order)
        else:
            self.repo.save_orders([order])
            pid = self.spawner([order["id"]])
        self.repo.save_synthesis(task_id, {"provider": provider, "status": "running",
                                           "pid": pid, "started_at": time.time()})
        return self.get(task_id)

    async def wait(self, task_id: str, timeout: float = 600) -> Task:
        """Block until no assignment/synthesis of the task is running (CLI/MCP helper)."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            task = self.get(task_id)
            busy = task.status == "running" or (task.synthesis or {}).get("status") == "running"
            if not busy:
                return task
            await asyncio.sleep(1.5)
        return self.get(task_id)

    def task_of_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        """Provenance for context results: which IAN task (and approach) produced this
        conversation, from the turn log. None for the user's own chats."""
        log = getattr(self.svc, "turn_log", None)
        if log is None:
            return None
        for r in log.for_conversation(conversation_id):
            if not r.task_id or (task := self.repo.task(r.task_id)) is None:
                continue
            a = next((x for x in task.assignments if x.id == r.assignment_id), None)
            role = a.approach if a else ("synthesis" if r.purpose == "task:synthesis" else None)
            return {"task_id": task.id, "task": task.title,
                    **({"approach": role} if role else {})}
        return None

    def trace(self, task_id: str) -> list[dict[str, Any]]:
        log = getattr(self.svc, "turn_log", None)
        if log is None:
            return []
        return [{"provider": r.provider, "purpose": r.purpose, "origin": r.origin,
                 "status": r.status, "conversation_id": r.conversation_id,
                 "assignment_id": r.assignment_id, "prompt_digest": r.prompt_digest,
                 "started_at": r.started_at, "finished_at": r.finished_at,
                 "error_code": r.error_code} for r in log.for_task(task_id)]

    # ---- internals -------------------------------------------------------------------

    def _run_prompt(self, task: Task, a: Assignment) -> str:
        prefix = (self.context.context_block(list(task.context_from), task.brief) + "\n\n---\n\n"
                  if task.context_from and self.context else "")
        return prefix + APPROACH_PROMPT.format(approach=a.approach, brief=task.brief)

    @staticmethod
    def _assignment(task: Task, assignment_id: str) -> Assignment:
        for a in task.assignments:
            if a.id == assignment_id:
                return a
        raise NotFound(f"No assignment {assignment_id} in {task.id}.",
                       hint="The task's status lists its assignment ids.")

    @staticmethod
    def _order(task_id: str, assignment_id: str, prompt: str, conversation_id: str | None,
               purpose: str, origin: str, run_kind: str) -> dict[str, Any]:
        return {"id": _new_id("ord"), "kind": "assignment", "task_id": task_id,
                "assignment_id": assignment_id, "prompt": prompt,
                "conversation_id": conversation_id, "purpose": purpose, "origin": origin,
                "run_kind": run_kind}

    def _dispatch(self, task_id: str, orders: list[dict[str, Any]]) -> Task:
        """Mark the orders' assignments running and start them (here or in a worker)."""
        if not orders:
            return self.get(task_id)
        if self.spawner is None:
            pid = os.getpid()
        else:
            self.repo.save_orders(orders)
            pid = self.spawner([o["id"] for o in orders])
        task = self.get(task_id)
        ids = {o["assignment_id"] for o in orders}
        for a in task.assignments:
            if a.id in ids:
                a.status, a.error, a.pid, a.started_at = "running", None, pid, time.time()
                a.finished_at = None
                self.repo.save_assignment(task_id, a)
        if self.spawner is None:
            for o in orders:
                self._start(o)
        return self.get(task_id)

    def _start(self, order: dict[str, Any]) -> None:
        job = asyncio.create_task(self._perform(order))
        self._running.add(job)
        job.add_done_callback(self._running.discard)

    async def _perform(self, o: dict[str, Any]) -> None:
        if o["kind"] == "synthesis":
            await self._synthesis(o["task_id"], o["provider"], o["prompt"], o["origin"])
        else:
            await self._execute(o["task_id"], o["assignment_id"], o["prompt"],
                                o.get("conversation_id"), o["purpose"], o["origin"],
                                o["run_kind"])

    async def run_orders(self, order_ids: list[str]) -> None:
        """Worker entry point: execute stored orders concurrently, then forget them."""
        orders = self.repo.load_orders(order_ids)
        try:
            await asyncio.gather(*(self._perform(o) for o in orders))
        finally:
            self.repo.delete_orders([o["id"] for o in orders])

    async def _update(self, task_id: str, assignment_id: str, **changes: Any) -> None:
        async with self._locks[assignment_id]:
            a = self._assignment(self.get(task_id), assignment_id)
            history_entry = changes.pop("history_entry", None)
            for k, v in changes.items():
                setattr(a, k, v)
            if history_entry:
                a.history.append(history_entry)
            self.repo.save_assignment(task_id, a)  # only this row: siblings run elsewhere

    async def _execute(self, task_id: str, assignment_id: str, prompt: str,
                       conversation_id: str | None, purpose: str, origin: str,
                       kind: str) -> None:
        a = self._assignment(self.get(task_id), assignment_id)
        trace = Trace(origin=origin, purpose=purpose, task_id=task_id,
                      assignment_id=assignment_id, run_id=task_id)
        request = AskRequest(a.provider, prompt, conversation_id=conversation_id,
                             model=None if conversation_id else a.model,
                             reasoning=None if conversation_id else a.reasoning,
                             tools=() if conversation_id else a.tools, trace=trace)
        try:
            r = await self.svc.ask(request)
            await self._update(
                task_id, assignment_id, status="done", result=r.text,
                conversation_id=r.conversation_id, url=r.url, applied=dict(r.applied),
                artifacts=[{"kind": x.kind, "path": str(x.path) if x.path else None,
                            "url": x.url} for x in r.artifacts],
                turns=a.turns + 1, finished_at=time.time(), error=None,
                history_entry={"kind": kind, "prompt": prompt if kind == "continue" else None,
                               "result": r.text, "at": time.time(),
                               "model": r.model, "elapsed_s": r.elapsed_s})
        except IanError as exc:
            await self._update(task_id, assignment_id, status="failed", error=exc.to_dict(),
                               finished_at=time.time())
        except Exception as exc:  # recorded, never lost
            await self._update(task_id, assignment_id, status="failed",
                               error={"code": "internal",
                                      "message": redact(f"{type(exc).__name__}: {exc}")},
                               finished_at=time.time())

    async def _synthesis(self, task_id: str, provider: str, prompt: str, origin: str) -> None:
        trace = Trace(origin=origin, purpose="task:synthesis", task_id=task_id, run_id=task_id)
        try:
            r = await self.svc.ask(AskRequest(provider, prompt, trace=trace))
            outcome: dict[str, Any] = {"status": "done", "text": r.text,
                                       "conversation_id": r.conversation_id, "url": r.url}
        except IanError as exc:
            outcome = {"status": "failed", "error": exc.to_dict()}
        except Exception as exc:  # recorded, never lost
            outcome = {"status": "failed", "error": {
                "code": "internal", "message": redact(f"{type(exc).__name__}: {exc}")}}
        current = self.get(task_id).synthesis or {}
        self.repo.save_synthesis(task_id, {**current, **outcome, "finished_at": time.time()})
