import asyncio

from ian.application.jobs import Job, JobRunner
from ian.domain.errors import QuotaExhausted
from ian.domain.models import AskRequest, AskResult
from ian.infrastructure.persistence.job_store import SqliteJobStore


async def _ok(req):
    await asyncio.sleep(0.01)
    return AskResult(provider=req.provider, text="informe", conversation_id="x:1")


async def _quota(req):
    raise QuotaExhausted("limit", hint="wait", provider=req.provider)


async def test_job_runs_in_background_and_records_result(tmp_path):
    runner = JobRunner(SqliteJobStore(tmp_path / "j.db"), _ok)
    job = runner.start(AskRequest("fake", "investiga", tools=("deep_research",)))
    assert runner.store.get(job.id).status == "running"
    await asyncio.sleep(0.1)
    done = runner.store.get(job.id)
    assert done.status == "done" and done.result["text"] == "informe"
    assert done.options == {"tools": ["deep_research"]}


async def test_job_failure_keeps_typed_error(tmp_path):
    runner = JobRunner(SqliteJobStore(tmp_path / "j.db"), _quota)
    job = runner.start(AskRequest("fake", "x"))
    await asyncio.sleep(0.05)
    failed = runner.store.get(job.id)
    assert failed.status == "failed" and failed.error["code"] == "quota_exhausted"


def test_running_job_of_dead_process_is_interrupted(tmp_path):
    store = SqliteJobStore(tmp_path / "j.db")
    store.save(Job(id="job_dead", provider="fake", prompt="p", options={}, status="running",
                   pid=999_999_999))
    assert store.get("job_dead").status == "interrupted"


def test_request_round_trip(tmp_path):
    from pathlib import Path

    from ian.application.jobs import request_from_dict, request_to_dict
    from ian.domain.models import Attachment

    req = AskRequest("chatgpt", "p", conversation_id="c", files=(Attachment(Path("a.txt")),),
                     model="m", tools=("deep_research",), fresh=True)
    back = request_from_dict(request_to_dict(req))
    assert (back.provider, back.prompt, back.conversation_id, back.model, back.tools,
            back.fresh, [f.path for f in back.files]) == (
        "chatgpt", "p", "c", "m", ("deep_research",), True, [Path("a.txt")])


def test_job_runs_in_a_detached_worker(monkeypatch):
    import os
    import time

    from ian import container
    from ian.domain.models import Credentials

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    monkeypatch.delenv("IAN_TASKS_INPROCESS", raising=False)
    caches = (container.service, container.jobs, container.job_worker, container.workspace_repo,
              container.context, container.tasks, container.task_worker)
    for f in caches:
        f.cache_clear()
    try:
        container.service().vault.save(Credentials("fake", "default"))
        runner = container.jobs()
        job = runner.start(AskRequest("fake", "informe largo"))
        assert job.pid != os.getpid()
        deadline = time.time() + 60
        while time.time() < deadline and runner.store.get(job.id).status == "running":
            time.sleep(0.3)
        done = runner.store.get(job.id)
        assert done.status == "done", done.error
        assert done.result["text"] == "echo#1: informe largo"
    finally:
        for f in caches:
            f.cache_clear()
