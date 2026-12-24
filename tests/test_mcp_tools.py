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


async def test_cancelling_an_unknown_job_is_a_typed_error(fresh_container):
    """`ian_job(cancel)` on an id IAN never issued answered `cancelled: false`, as if the
    job existed but could not be stopped; `status` on the same id says job_not_found."""
    from mcp.server.mcpserver.exceptions import ToolError

    with pytest.raises(ToolError) as exc:
        await mcp_server.ian_job(job_id="job_nope", action="cancel")
    err = json.loads(str(exc.value))
    assert err["code"] == "job_not_found" and err["hint"]
    container.jobs().store.save(Job(id="job_done", provider="fake", prompt="p", options={},
                                    status="done", result={"text": "t"}))
    out = await mcp_server.ian_job(job_id="job_done", action="cancel")
    assert out == {"job_id": "job_done", "cancelled": False, "status": "done"}


def test_agent_facing_text_names_only_real_cli_commands():
    """A drift hint told agents to run `ian verify gemini`, a command that does not exist.
    Every `ian <command>` IAN tells an agent or user to run must be a real command."""
    import re
    from pathlib import Path

    import typer.main

    from ian.interfaces.cli import app

    commands = set(typer.main.get_command(app).commands)  # type: ignore[attr-defined]
    root = Path(mcp_server.__file__).resolve().parents[1]
    named = {m for f in root.rglob("*.py")
             for m in re.findall(r"`ian ([a-z][a-z-]*)", f.read_text(encoding="utf-8"))}
    assert named and named <= commands, sorted(named - commands)
