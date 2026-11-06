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
