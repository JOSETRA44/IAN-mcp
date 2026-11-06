import pytest

from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.application.tasks import AssignmentSpec, TaskService
from ian.domain.errors import ConversationNotFound, UnknownProvider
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
    with pytest.raises(ConversationNotFound):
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
    with pytest.raises(ConversationNotFound):
        service.create_task("ws_nope", "t", "b", [AssignmentSpec("fake")])
    ws = service.create_workspace("w")
    with pytest.raises(UnknownProvider):
        service.create_task(ws.id, "t", "b", [AssignmentSpec("nope")])


def test_running_assignment_of_dead_process_is_interrupted(ts):
    _, repo = ts
    t = Task(id="task_x", workspace_id="ws", title="t", brief="b", created_at=1, updated_at=1)
    t.assignments = [Assignment(id="asg_x", task_id="task_x", provider="fake", approach="a",
                                status="running", pid=999_999_999)]
    repo.save_task(t)
    assert repo.task("task_x").assignments[0].status == "interrupted"
