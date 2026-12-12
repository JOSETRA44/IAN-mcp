"""MCP tool shaping, called in-process (the stdio round trip is in tools/e2e_mcp.py)."""

import json

import pytest

from ian import container
from ian.application.jobs import Job
from ian.interfaces import mcp_server

CACHES = (container.service, container.jobs, container.job_worker, container.workspace_repo,
          container.context, container.tasks, container.task_worker)


@pytest.fixture
def fresh_container(monkeypatch):
    monkeypatch.setenv("IAN_ENABLE_FAKE", "1")
    for f in CACHES:
        f.cache_clear()
    yield
    for f in CACHES:
        f.cache_clear()


async def test_ian_job_clips_long_results_like_ian_ask(fresh_container):
    """Deep research reports are long; ian_job returned them whole into the agent's
    context while ian_ask clips (regression)."""
    report = "x" * 10_000
    container.jobs().store.save(Job(id="job_long", provider="fake", prompt="p", options={},
                                    status="done", result={"text": report,
                                                           "conversation_id": "fake:c"}))
    concise = await mcp_server.ian_job(job_id="job_long")
    assert concise["result"]["truncated"] is True
    assert len(concise["result"]["text"]) < 4100
    detailed = await mcp_server.ian_job(job_id="job_long", response_format="detailed")
    assert detailed["result"]["text"] == report and "truncated" not in detailed["result"]
    assert "cached_at" not in concise["result"]


async def test_ian_job_says_when_the_answer_came_from_the_cache(fresh_container):
    container.jobs().store.save(Job(id="job_c", provider="fake", prompt="p", options={},
                                    status="done", result={"text": "t", "cached_at": 1.0e9}))
    out = await mcp_server.ian_job(job_id="job_c")
    assert out["result"]["cached_at"].startswith("2001-09-")


async def test_task_errors_reach_the_agent_typed(fresh_container):
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError) as missing:
        await mcp_server.ian_task(action="status", task_id="task_nope")
    with pytest.raises(ToolError) as no_id:
        await mcp_server.ian_task(action="run")
    a, b = (json.loads(str(e.value)) for e in (missing, no_id))
    assert (a["code"], b["code"]) == ("not_found", "bad_request")
    assert a["hint"] and b["hint"]
