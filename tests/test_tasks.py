import pytest

from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.application.tasks import AssignmentSpec, TaskService
from ian.domain.errors import BadRequest, NotFound, NotReady, UnknownProvider
from ian.domain.models import Assignment, Credentials, Task
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.infrastructure.persistence.workspace_repo import SqliteWorkspaceRepo
from ian.providers.fake import FakeAdapter


@pytest.fixture
def ts(tmp_path, vault):
    vault.save(Credentials("fake", "default"))
    repo = SqliteWorkspaceRepo(tmp_path / "w.db")
    svc = IanService(ProviderRegistry({"fake": FakeAdapter()}), vault,
                     SqliteConversationRepo(tmp_path / "c.db"), turn_log=repo)
    return TaskService(svc, repo), repo


async def test_full_task_flow_with_trace(ts):
    service, _ = ts
    ws = service.create_workspace("Proyecto X")
    task = service.create_task(ws.id, "Plan", "Diseña un plan de migración", [
        AssignmentSpec("fake", "Crítico"), AssignmentSpec("fake", "Implementador")])
    assert task.status == "pending" or task.status in ("draft", "running")
    service.run(task.id, origin="mcp")
    done = await service.wait(task.id, timeout=10)
    assert done.status == "done"
    a, b = done.assignments
    assert a.conversation_id != b.conversation_id  # independent threads
    assert "Your approach: Crítico" in a.result and len(a.history) == 1

    service.continue_assignment(task.id, a.id, "Detalla el paso 2", origin="ui")
    done = await service.wait(task.id, timeout=10)
    a2 = done.assignments[0]
    assert a2.turns == 2 and a2.history[-1]["kind"] == "continue"
    assert a2.result.startswith("echo#2")  # same conversation, next turn

    service.cross_review(task.id)
    # synthesizing while reviews run would mix versions: it is refused until they finish
    with pytest.raises(NotReady):
        service.synthesize(task.id, "fake")
    await service.wait(task.id, timeout=10)
    service.synthesize(task.id, "fake")
    done = await service.wait(task.id, timeout=10)
    assert all(x.history[-1]["kind"] == "review" for x in done.assignments)
    assert done.synthesis["status"] == "done" and "Agreements" in done.synthesis["text"]

    trace = service.trace(task.id)
    purposes = [t["purpose"] for t in trace]
    assert purposes.count("task") == 2 and "task:continue" in purposes
    assert purposes.count("task:review") == 2 and "task:synthesis" in purposes
    assert all(t["status"] == "done" for t in trace)
    assert {t["origin"] for t in trace} >= {"mcp", "ui"}
    # every assignment turn is linked to its assignment and conversation
    assert all(t["conversation_id"] for t in trace)


async def test_workspace_is_shared_through_the_store(ts, tmp_path):
    service, _ = ts
    ws = service.create_workspace("Compartido")
    service.create_task(ws.id, "T", "b", [AssignmentSpec("fake")])
    other_process_view = SqliteWorkspaceRepo(tmp_path / "w.db")
    assert [t.title for t in other_process_view.tasks(ws.id)] == ["T"]


def test_validation(ts):
    service, _ = ts
    with pytest.raises(NotFound):
        service.create_task("ws_nope", "t", "b", [AssignmentSpec("fake")])
    ws = service.create_workspace("w")
    with pytest.raises(UnknownProvider):
        service.create_task(ws.id, "t", "b", [AssignmentSpec("nope")])


def test_task_errors_are_typed_with_hints(ts):
    """Agents key on `code`: a missing task must not read as a missing conversation, nor
    an empty assignment list as an unknown provider (regression)."""
    service, _ = ts
    ws = service.create_workspace("w")
    with pytest.raises(BadRequest) as empty:
        service.create_task(ws.id, "t", "b", [])
    with pytest.raises(NotFound) as task:
        service.get("task_nope")
    t = service.create_task(ws.id, "t", "b", [AssignmentSpec("fake")])
    with pytest.raises(NotFound) as asg:
        service.continue_assignment(t.id, "asg_nope", "x")
    with pytest.raises(NotReady) as early:
        service.continue_assignment(t.id, t.assignments[0].id, "x")
    with pytest.raises(NotReady):
        service.cross_review(t.id)
    codes = [e.value.code for e in (empty, task, asg, early)]
    assert codes == ["bad_request", "not_found", "not_found", "not_ready"]
    assert all(e.value.hint for e in (empty, task, asg, early))


def test_running_assignment_of_dead_process_is_interrupted(ts):
    _, repo = ts
    t = Task(id="task_x", workspace_id="ws", title="t", brief="b", created_at=1, updated_at=1)
    t.assignments = [Assignment(id="asg_x", task_id="task_x", provider="fake", approach="a",
                                status="running", pid=999_999_999)]
    repo.save_task(t)
    assert repo.task("task_x").assignments[0].status == "interrupted"


async def test_rerun_one_assignment_keeps_history(ts):
    service, _ = ts
    ws = service.create_workspace("W")
    task = service.create_task(ws.id, "T", "brief", [AssignmentSpec("fake", "A"),
                                                     AssignmentSpec("fake", "B")])
    service.run(task.id)
    done = await service.wait(task.id, timeout=10)
    first = done.assignments[0]
    service.rerun(task.id, first.id)
    again = await service.wait(task.id, timeout=10)
    a = again.assignments[0]
    assert a.status == "done" and a.conversation_id != first.conversation_id
    assert [h["kind"] for h in a.history] == ["run", "rerun"]
    assert len(again.assignments[1].history) == 1  # sibling untouched


async def test_verdicts_archive_delete(ts):
    service, repo = ts
    ws = service.create_workspace("W")
    task = service.create_task(ws.id, "T", "brief", [AssignmentSpec("fake", "A"),
                                                     AssignmentSpec("fake", "B")])
    service.run(task.id)
    await service.wait(task.id, timeout=10)
    a, b = (x.id for x in service.get(task.id).assignments)
    service.judge(task.id, a, "preferred")
    t = service.judge(task.id, b, "preferred")  # preferred is exclusive
    assert [x.verdict for x in t.assignments] == ["useful", "preferred"]
    with pytest.raises(BadRequest):
        service.judge(task.id, a, "great")
    assert sorted(v for _, _, v, _ in repo.verdicts_since(0)) == ["preferred", "useful"]
    assert service.judge(task.id, a, "wrong", by="mcp").assignments[0].verdict_by == "mcp"
    service.archive(task.id)
    assert repo.tasks(ws.id) == [] and repo.tasks(ws.id, archived=True)[0].id == task.id
    service.delete(task.id)
    assert repo.task(task.id) is None and repo.for_task(task.id)  # audit log survives


def test_tasks_table_gains_archived_column(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    with sqlite3.connect(db) as c:  # schema of the first release
        c.execute("CREATE TABLE tasks (id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, "
                  "title TEXT NOT NULL, brief TEXT NOT NULL, context_from TEXT NOT NULL, "
                  "synthesis TEXT, created_at REAL NOT NULL, updated_at REAL NOT NULL)")
        c.execute("INSERT INTO tasks VALUES ('t1','w','T','b','[]',NULL,1,2)")
    repo = SqliteWorkspaceRepo(db)
    assert repo.task("t1").archived is False and repo.tasks("w")[0].id == "t1"


async def test_conversation_provenance_points_to_task_and_approach(ts):
    service, _ = ts
    ws = service.create_workspace("W")
    task = service.create_task(ws.id, "Caché API", "brief", [AssignmentSpec("fake", "Crítico")])
    service.run(task.id)
    done = await service.wait(task.id, timeout=10)
    cid = done.assignments[0].conversation_id
    assert service.task_of_conversation(cid) == {"task_id": task.id, "task": "Caché API",
                                                 "approach": "Crítico"}
    assert service.task_of_conversation("fake:someone-elses-chat") is None


def test_task_work_runs_in_a_detached_worker_and_survives_the_caller(monkeypatch):
    """The UI/MCP process only records orders; a separate `ian worker` executes them."""
    import os
    import time as _time

    from ian import container

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    monkeypatch.delenv("IAN_TASKS_INPROCESS", raising=False)
    for f in (container.service, container.context, container.tasks, container.workspace_repo,
              container.task_worker):
        f.cache_clear()
    try:
        container.service().vault.save(Credentials("fake", "default"))
        ts = container.tasks()
        ws = ts.create_workspace("W")
        task = ts.create_task(ws.id, "T", "brief", [AssignmentSpec("fake", "A"),
                                                    AssignmentSpec("fake", "B")])
        started = ts.run(task.id, origin="ui")  # no event loop needed: nothing runs here
        pids = {a.pid for a in started.assignments}
        assert len(pids) == 1 and os.getpid() not in pids
        deadline = _time.time() + 60
        while _time.time() < deadline and ts.get(task.id).status != "done":
            _time.sleep(0.3)
        done = ts.get(task.id)
        assert done.status == "done", [a.error for a in done.assignments]
        assert all(a.result and a.result.startswith("echo#1") for a in done.assignments)
        assert ts.repo.load_orders([o for o in ("x",)]) == []  # orders consumed
    finally:
        for f in (container.service, container.context, container.tasks,
                  container.workspace_repo, container.task_worker):
            f.cache_clear()


async def test_prune_keeps_turns_of_existing_tasks(ts):
    import time as _time

    service, repo = ts
    ws = service.create_workspace("W")
    task = service.create_task(ws.id, "T", "b", [AssignmentSpec("fake", "A")])
    service.run(task.id)
    await service.wait(task.id, timeout=10)
    await service.svc.ask(__import__("ian.domain.models", fromlist=["AskRequest"])
                          .AskRequest("fake", "loose question"))
    assert len(repo.turns_since(0)) == 2
    assert repo.prune_turns(_time.time() + 1) == 1  # only the loose one
    assert [t.task_id for t in repo.turns_since(0)] == [task.id]


async def test_review_queue_lists_only_unrated_results_of_active_tasks(ts):
    service, _ = ts
    ws = service.create_workspace("W")
    t1 = service.create_task(ws.id, "Uno", "b", [AssignmentSpec("fake", "A"),
                                                 AssignmentSpec("fake", "B")])
    t2 = service.create_task(ws.id, "Dos", "b", [AssignmentSpec("fake", "C")])
    for t in (t1, t2):
        service.run(t.id)
        await service.wait(t.id, timeout=10)
    assert len(service.review_queue()) == 3
    a = service.get(t1.id).assignments[0]
    service.judge(t1.id, a.id, "useful")
    service.archive(t2.id)
    q = service.review_queue()
    assert [(x["task"], x["approach"]) for x in q] == [("Uno", "B")]
    assert q[0]["result"].startswith("echo#1")
