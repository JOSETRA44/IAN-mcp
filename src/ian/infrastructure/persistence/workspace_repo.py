"""SQLite store for workspaces, tasks, assignments and the turn audit log.

Same database file as conversations/jobs/context, so a task created in the web UI is
visible to `ian mcp` and the CLI, and vice versa. Running assignments record the process
id that runs them; one whose process died is reported as `interrupted`.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict
from pathlib import Path

from ian.domain.models import Assignment, Task, TurnRecord, Workspace
from ian.infrastructure.persistence.job_store import _pid_alive

_SCHEMA = """
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL, created_at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS tasks (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, title TEXT NOT NULL, brief TEXT NOT NULL,
  context_from TEXT NOT NULL, synthesis TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS ix_tasks_ws ON tasks(workspace_id, updated_at);
CREATE TABLE IF NOT EXISTS assignments (
  id TEXT PRIMARY KEY, task_id TEXT NOT NULL, position INTEGER NOT NULL, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_asg_task ON assignments(task_id, position);
CREATE TABLE IF NOT EXISTS turns (
  id TEXT PRIMARY KEY, provider TEXT NOT NULL, origin TEXT NOT NULL, purpose TEXT NOT NULL,
  prompt_digest TEXT NOT NULL, prompt_head TEXT NOT NULL, status TEXT NOT NULL,
  started_at REAL NOT NULL, conversation_id TEXT, task_id TEXT, assignment_id TEXT,
  run_id TEXT, error_code TEXT, finished_at REAL);
CREATE INDEX IF NOT EXISTS ix_turns_task ON turns(task_id, started_at);
CREATE INDEX IF NOT EXISTS ix_turns_conv ON turns(conversation_id, started_at);
CREATE INDEX IF NOT EXISTS ix_turns_started ON turns(started_at);
CREATE TABLE IF NOT EXISTS work_orders (
  id TEXT PRIMARY KEY, task_id TEXT NOT NULL, data TEXT NOT NULL, created_at REAL NOT NULL);
"""
_TURN_COLUMNS = ("id", "provider", "origin", "purpose", "prompt_digest", "prompt_head",
                 "status", "started_at", "conversation_id", "task_id", "assignment_id",
                 "run_id", "error_code", "finished_at", "model", "rung", "tools_used", "cached",
                 "error_message")
# Columns added after the first release: (name, sql type) — migrated in place.
_TURN_ADDED = (("model", "TEXT"), ("rung", "TEXT"), ("tools_used", "TEXT"),
               ("cached", "INTEGER NOT NULL DEFAULT 0"), ("error_message", "TEXT"))


class SqliteWorkspaceRepo:
    def __init__(self, db: Path):
        self.db = db
        with closing(self._c()) as c, c:
            c.executescript(_SCHEMA)
            have = {r[1] for r in c.execute("PRAGMA table_info(turns)")}
            for name, sqltype in _TURN_ADDED:
                if name not in have:
                    c.execute(f"ALTER TABLE turns ADD COLUMN {name} {sqltype}")
            if "archived" not in {r[1] for r in c.execute("PRAGMA table_info(tasks)")}:
                c.execute("ALTER TABLE tasks ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")

    def _c(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db, timeout=10)

    # ---- workspaces ------------------------------------------------------------------

    def save_workspace(self, ws: Workspace) -> None:
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO workspaces VALUES (?,?,?,?)",
                      (ws.id, ws.name, ws.description, ws.created_at))

    def workspaces(self) -> list[Workspace]:
        with closing(self._c()) as c:
            rows = c.execute("SELECT * FROM workspaces ORDER BY created_at DESC").fetchall()
        return [Workspace(*r) for r in rows]

    def workspace(self, ws_id: str) -> Workspace | None:
        with closing(self._c()) as c:
            r = c.execute("SELECT * FROM workspaces WHERE id=?", (ws_id,)).fetchone()
        return Workspace(*r) if r else None

    # ---- tasks -----------------------------------------------------------------------

    def save_task(self, task: Task) -> None:
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO tasks (id, workspace_id, title, brief, "
                      "context_from, synthesis, created_at, updated_at, archived) "
                      "VALUES (?,?,?,?,?,?,?,?,?)",
                      (task.id, task.workspace_id, task.title, task.brief,
                       json.dumps(list(task.context_from)),
                       json.dumps(task.synthesis, ensure_ascii=False) if task.synthesis
                       else None, task.created_at, task.updated_at, int(task.archived)))
            c.execute("DELETE FROM assignments WHERE task_id=?", (task.id,))
            c.executemany("INSERT INTO assignments VALUES (?,?,?,?)", [
                (a.id, task.id, i, json.dumps({**asdict(a), "tools": list(a.tools)},
                                              ensure_ascii=False))
                for i, a in enumerate(task.assignments)])

    def save_assignment(self, task_id: str, a: Assignment) -> None:
        """Write one assignment row (and touch the task) — safe across processes."""
        data = json.dumps({**asdict(a), "tools": list(a.tools)}, ensure_ascii=False)
        with closing(self._c()) as c, c:
            c.execute("UPDATE assignments SET data=? WHERE id=? AND task_id=?",
                      (data, a.id, task_id))
            c.execute("UPDATE tasks SET updated_at=? WHERE id=?", (time.time(), task_id))

    def save_synthesis(self, task_id: str, synthesis: dict) -> None:
        with closing(self._c()) as c, c:
            c.execute("UPDATE tasks SET synthesis=?, updated_at=? WHERE id=?",
                      (json.dumps(synthesis, ensure_ascii=False), time.time(), task_id))

    def set_archived(self, task_id: str, archived: bool) -> None:
        with closing(self._c()) as c, c:
            c.execute("UPDATE tasks SET archived=? WHERE id=?", (int(archived), task_id))

    # ---- work orders (what a detached worker must execute) ---------------------------

    def save_orders(self, orders: list[dict]) -> None:
        with closing(self._c()) as c, c:
            c.executemany("INSERT INTO work_orders VALUES (?,?,?,?)", [
                (o["id"], o["task_id"], json.dumps(o, ensure_ascii=False), time.time())
                for o in orders])

    def load_orders(self, ids: list[str]) -> list[dict]:
        with closing(self._c()) as c:
            rows = c.execute(f"SELECT data FROM work_orders WHERE id IN "
                             f"({','.join('?' * len(ids))})", ids).fetchall() if ids else []
        return [json.loads(r[0]) for r in rows]

    def delete_orders(self, ids: list[str]) -> None:
        with closing(self._c()) as c, c:
            c.executemany("DELETE FROM work_orders WHERE id=?", [(i,) for i in ids])

    def task(self, task_id: str) -> Task | None:
        with closing(self._c()) as c:
            r = c.execute("SELECT id, workspace_id, title, brief, context_from, synthesis, "
                          "created_at, updated_at, archived FROM tasks WHERE id=?",
                          (task_id,)).fetchone()
            if not r:
                return None
            arows = c.execute("SELECT data FROM assignments WHERE task_id=? ORDER BY position",
                              (task_id,)).fetchall()
        task = Task(id=r[0], workspace_id=r[1], title=r[2], brief=r[3],
                    context_from=tuple(json.loads(r[4])),
                    synthesis=json.loads(r[5]) if r[5] else None,
                    created_at=r[6], updated_at=r[7], archived=bool(r[8]))
        for (data,) in arows:
            d = json.loads(data)
            d["tools"] = tuple(d.get("tools") or ())
            a = Assignment(**d)
            if a.status == "running" and a.pid and a.pid != os.getpid() and \
                    not _pid_alive(a.pid):
                a.status = "interrupted"
                a.error = {"code": "interrupted", "message": "The IAN process running this "
                           "assignment ended before it finished.", "hint": "Run it again."}
            task.assignments.append(a)
        s = task.synthesis
        spid = s.get("pid") if s else None
        if s and s.get("status") == "running" and isinstance(spid, int) and spid \
                and spid != os.getpid() and not _pid_alive(spid):
            task.synthesis = {**s, "status": "failed", "error": {
                "code": "interrupted", "message": "The IAN process running the synthesis ended "
                "before it finished.", "hint": "Run it again."}}
        return task

    def tasks(self, ws_id: str, archived: bool = False) -> list[Task]:
        with closing(self._c()) as c:
            ids = [r[0] for r in c.execute(
                "SELECT id FROM tasks WHERE workspace_id=? AND archived=? "
                "ORDER BY updated_at DESC", (ws_id, int(archived)))]
        return [t for i in ids if (t := self.task(i))]

    def delete_task(self, task_id: str) -> None:
        # The turn log is kept on purpose: it is the audit trail of what was sent.
        with closing(self._c()) as c, c:
            c.execute("DELETE FROM assignments WHERE task_id=?", (task_id,))
            c.execute("DELETE FROM tasks WHERE id=?", (task_id,))

    def unrated(self, limit: int = 50) -> list[dict]:
        """Finished, unrated results of active tasks, newest first (the review queue)."""
        with closing(self._c()) as c:
            rows = c.execute(
                "SELECT t.id, t.title, a.data FROM assignments a JOIN tasks t ON t.id=a.task_id"
                " WHERE t.archived=0 ORDER BY t.updated_at DESC").fetchall()
        out = []
        for task_id, title, data in rows:
            d = json.loads(data)
            if d.get("status") == "done" and not d.get("verdict") and d.get("result"):
                out.append({"task_id": task_id, "task": title, "assignment_id": d["id"],
                            "provider": d["provider"], "approach": d.get("approach"),
                            "model": (d.get("applied") or {}).get("model") or d.get("model"),
                            "result": d["result"], "finished_at": d.get("finished_at")})
                if len(out) >= limit:
                    break
        return out

    def verdicts_since(self, since: float) -> list[tuple[str, str, str | None, str | None]]:
        """(provider, approach, verdict, verdict_by) of every finished assignment in tasks
        updated since `since`."""
        with closing(self._c()) as c:
            rows = c.execute("SELECT a.data FROM assignments a JOIN tasks t ON t.id=a.task_id "
                             "WHERE t.updated_at>=?", (since,)).fetchall()
        out = []
        for (data,) in rows:
            d = json.loads(data)
            if d.get("status") == "done":
                out.append((d["provider"], d.get("approach", ""), d.get("verdict"),
                            d.get("verdict_by")))
        return out

    # ---- turn log --------------------------------------------------------------------

    def start(self, record: TurnRecord) -> None:
        values = asdict(record)
        with closing(self._c()) as c, c:
            c.execute(f"INSERT OR REPLACE INTO turns ({','.join(_TURN_COLUMNS)}) VALUES "
                      f"({','.join('?' * len(_TURN_COLUMNS))})",
                      tuple(int(values[k]) if k == "cached" else values[k]
                            for k in _TURN_COLUMNS))

    def finish(self, record: TurnRecord) -> None:
        self.start(record)

    def _turns(self, column: str, value: str) -> list[TurnRecord]:
        assert column in ("task_id", "conversation_id")  # never interpolate user input
        with closing(self._c()) as c:
            rows = c.execute(f"SELECT {','.join(_TURN_COLUMNS)} FROM turns WHERE {column}=? "
                             "ORDER BY started_at", (value,)).fetchall()
        return [self._turn(r) for r in rows]

    @staticmethod
    def _turn(row: tuple) -> TurnRecord:
        d = dict(zip(_TURN_COLUMNS, row, strict=True))
        d["cached"] = bool(d["cached"])
        return TurnRecord(**d)

    def turns_since(self, since: float) -> list[TurnRecord]:
        with closing(self._c()) as c:
            rows = c.execute(f"SELECT {','.join(_TURN_COLUMNS)} FROM turns WHERE started_at>=? "
                             "ORDER BY started_at", (since,)).fetchall()
        return [self._turn(r) for r in rows]

    def prune_turns(self, before: float) -> int:
        """Delete turns older than `before`, except those of tasks that still exist (they
        are those tasks' audit trail and go when the task is deleted). Returns the count."""
        with closing(self._c()) as c, c:
            cur = c.execute("DELETE FROM turns WHERE started_at < ? AND (task_id IS NULL OR "
                            "task_id NOT IN (SELECT id FROM tasks))", (before,))
            return cur.rowcount

    def for_task(self, task_id: str) -> list[TurnRecord]:
        return self._turns("task_id", task_id)

    def for_conversation(self, conversation_id: str) -> list[TurnRecord]:
        return self._turns("conversation_id", conversation_id)
