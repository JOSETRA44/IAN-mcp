import asyncio
import os

import pytest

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
    from ian.domain.models import Attachment, Trace

    trace = Trace(origin="mcp", purpose="ask", task_id="t", run_id="r")
    req = AskRequest("chatgpt", "p", conversation_id="c", files=(Attachment(Path("a.txt")),),
                     model="m", tools=("deep_research",), fresh=True, trace=trace)
    back = request_from_dict(request_to_dict(req))
    assert (back.provider, back.prompt, back.conversation_id, back.model, back.tools,
            back.fresh, [f.path for f in back.files], back.trace) == (
        "chatgpt", "p", "c", "m", ("deep_research",), True, [Path("a.txt")], trace)
    old_order = request_to_dict(req)
    del old_order["trace"]  # orders written before the trace was stored still load
    assert request_from_dict(old_order).trace is None


def test_job_runs_in_a_detached_worker(monkeypatch):
    import os
    import time

    from ian import container
    from ian.domain.models import Credentials, Trace

    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    monkeypatch.delenv("IAN_TASKS_INPROCESS", raising=False)
    caches = (container.service, container.jobs, container.job_worker, container.workspace_repo,
              container.context, container.tasks, container.task_worker)
    for f in caches:
        f.cache_clear()
    try:
        container.service().vault.save(Credentials("fake", "default"))
        runner = container.jobs()
        job = runner.start(AskRequest("fake", "informe largo", trace=Trace(origin="mcp")))
        assert job.pid != os.getpid() and job.worker
        deadline = time.time() + 60
        while time.time() < deadline and runner.store.get(job.id).status == "running":
            time.sleep(0.3)
        done = runner.store.get(job.id)
        assert done.status == "done", done.error
        assert done.result["text"] == "echo#1: informe largo"
        # regression: the worker recorded MCP background jobs as `cli` turns
        turn = container.workspace_repo().for_conversation(done.result["conversation_id"])
        assert [t.origin for t in turn] == ["mcp"]
    finally:
        for f in caches:
            f.cache_clear()


def _sleeper():
    import subprocess
    import sys

    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                            start_new_session=True)


@pytest.mark.skipif(os.name == "nt", reason="zombies are a POSIX thing")
def test_crashed_worker_is_interrupted_not_running_forever(tmp_path):
    """A worker killed before writing its result (OOM, kill -9) is a zombie child of the
    MCP/UI process; kill(pid, 0) still succeeds on it, so the job read `running` forever."""
    import signal
    import time

    proc = _sleeper()
    pid = proc.pid
    del proc  # like spawn_worker: the Popen object is dropped, nobody waits on it
    os.kill(pid, signal.SIGKILL)
    time.sleep(0.3)
    store = SqliteJobStore(tmp_path / "j.db")
    store.save(Job(id="job_z", provider="fake", prompt="p", options={}, status="running",
                   pid=pid, worker=True))
    assert store.get("job_z").status == "interrupted"


def test_cancel_never_signals_a_process_that_is_not_a_dedicated_worker(tmp_path):
    """IAN_TASKS_INPROCESS=1: the job's pid is another agent's `ian mcp` (or the UI).
    Cancelling from a different process used to SIGTERM that whole server."""
    proc = _sleeper()
    try:
        store = SqliteJobStore(tmp_path / "j.db")
        store.save(Job(id="job_in", provider="fake", prompt="p", options={},
                       status="running", pid=proc.pid))
        runner = JobRunner(store, _ok)
        assert runner.cancel("job_in") is False
        assert proc.poll() is None and store.get("job_in").status == "running"

        store.save(Job(id="job_w", provider="fake", prompt="p", options={},
                       status="running", pid=proc.pid, worker=True))
        assert runner.cancel("job_w") is True
        assert proc.wait(timeout=10) != 0 and store.get("job_w").status == "cancelled"
    finally:
        proc.kill()
        proc.wait()


def test_jobs_table_gains_worker_column(tmp_path):
    import sqlite3

    db = tmp_path / "old.db"
    with sqlite3.connect(db) as c:  # schema of 0.2.0
        c.execute("CREATE TABLE jobs (id TEXT PRIMARY KEY, provider TEXT NOT NULL, "
                  "prompt TEXT NOT NULL, options TEXT NOT NULL, status TEXT NOT NULL, "
                  "result TEXT, error TEXT, pid INTEGER NOT NULL, created_at REAL NOT NULL, "
                  "updated_at REAL NOT NULL)")
        c.execute("INSERT INTO jobs VALUES ('job_old','fake','p','{}','done',"
                  "'{\"text\": \"ok\"}',NULL,1,1.0,1.0)")
    store = SqliteJobStore(db)
    old = store.get("job_old")
    assert old is not None and old.result == {"text": "ok"} and old.worker is False
    store.save(Job(id="job_new", provider="fake", prompt="p", options={}, status="done",
                   worker=True))
    assert store.get("job_new").worker is True


def test_cli_cancels_a_worker_job():
    from typer.testing import CliRunner

    from ian import container
    from ian.interfaces.cli import app

    container.jobs.cache_clear()
    proc = _sleeper()
    try:
        store = container.jobs().store
        store.save(Job(id="job_cli", provider="fake", prompt="p", options={},
                       status="running", pid=proc.pid, worker=True))
        store.save(Job(id="job_done", provider="fake", prompt="p", options={}, status="done"))
        cli = CliRunner()
        ok = cli.invoke(app, ["jobs", "job_cli", "--cancel"])
        assert ok.exit_code == 0 and "Cancelled job_cli" in ok.output
        assert proc.wait(timeout=10) != 0 and store.get("job_cli").status == "cancelled"
        done = cli.invoke(app, ["jobs", "job_done", "--cancel"])
        assert done.exit_code == 1 and "done" in done.output
    finally:
        proc.kill()
        proc.wait()
        container.jobs.cache_clear()


def test_cli_unknown_job_fails():
    """`ian jobs <unknown id>` printed {"error": "not found"} and exited 0 (success)."""
    from typer.testing import CliRunner

    from ian import container
    from ian.interfaces.cli import app

    container.jobs.cache_clear()
    try:
        out = CliRunner().invoke(app, ["jobs", "job_nope"])
        assert out.exit_code == 1 and "No such job" in out.output
    finally:
        container.jobs.cache_clear()
