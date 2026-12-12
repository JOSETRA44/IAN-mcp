"""Smoke test of an INSTALLED IAN (wheel/pip/uvx), on any OS, with no account.

Uses the offline `fake` provider in a throw-away IAN_HOME and checks, as a user would:
CLI, vault without an OS keyring, a real MCP stdio session (handshake, tools, ask,
continue, typed error), the `ian-mcp` executable MCP registries launch (`uvx ian-mcp`),
a task run by a detached worker, and the web UI's API (incl. its loopback-only Host rule).
Usage: python tools/smoke_installed.py   (exit 0 = all good)
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HOME = Path(tempfile.mkdtemp(prefix="ian-smoke-"))
os.environ.update(IAN_HOME=str(HOME), IAN_ENABLE_FAKE="1",
                  IAN_VAULT_KEY=base64.b64encode(os.urandom(32)).decode())
IAN = shutil.which("ian") or sys.exit("`ian` is not on PATH: install the package first")
IAN_MCP = shutil.which("ian-mcp") or sys.exit("`ian-mcp` is not on PATH")
ok = 0


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok
    if not cond:
        print(f"  ✗ {name} {detail}")
        sys.exit(1)
    ok += 1
    print(f"  ✓ {name}")


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([IAN, *args], capture_output=True, text=True, encoding="utf-8",
                          timeout=120)


async def mcp_session() -> None:
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=IAN, args=["mcp"], env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        names = {t.name for t in (await s.list_tools()).tools}
        check("MCP handshake + 7 tools", init.server_info.name == "ian" and len(names) == 7,
              str(names))
        a = (await s.call_tool("ian_ask", {"provider": "fake", "prompt": "hola"})
             ).structured_content
        check("ian_ask over MCP", a["text"].startswith("echo#1"), str(a))
        b = (await s.call_tool("ian_ask", {"provider": "fake", "prompt": "y?",
                                           "conversation_id": a["conversation_id"]})
             ).structured_content
        check("continue the same conversation", b["text"].startswith("echo#2"), str(b))
        bad = await s.call_tool("ian_ask", {"provider": "nope", "prompt": "x"})
        check("typed, actionable error", bad.is_error and "unknown_provider" in bad.content[0].text)
        p = (await s.call_tool("ian_providers", {})).structured_content
        fake = next(x for x in p["providers"] if x["id"] == "fake")
        check("health measured from the turns just made", fake["health"]["health"] == "ok")


async def registry_entrypoint() -> None:
    """What server.json declares: the `ian-mcp` script on stdio, announcing its version."""
    from importlib.metadata import version

    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    params = StdioServerParameters(command=IAN_MCP, args=[], env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        tools = {t.name for t in (await s.list_tools()).tools}
        check("`ian-mcp` handshake (registry entry point) reports the package version",
              init.server_info.name == "ian" and init.server_info.version == version("ian-mcp")
              and "ian_ask" in tools, f"{init.server_info} {tools}")


def main() -> None:
    print(f"IAN smoke test · python {sys.version.split()[0]} · {sys.platform}")
    r = run("--help")
    check("CLI starts", r.returncode == 0 and "mcp" in r.stdout, r.stderr[-300:])
    from ian.container import service
    from ian.domain.models import Credentials

    service().vault.save(Credentials("fake", "default"))
    check("encrypted vault works without an OS keyring", service().vault.load("fake", "default")
          is not None)
    r = run("ask", "fake", "desde la CLI", "--json")
    check("ian ask (CLI)", r.returncode == 0 and "echo#1" in r.stdout, r.stderr[-300:])
    asyncio.run(mcp_session())
    asyncio.run(registry_entrypoint())
    r = subprocess.run([IAN, "install", "skill", "--apply"], capture_output=True, text=True,
                       encoding="utf-8", timeout=60, env={**os.environ, "HOME": str(HOME),
                                                         "USERPROFILE": str(HOME)})
    check("ian install skill (from the installed package)",
          r.returncode == 0 and (HOME / ".claude" / "skills" / "ian" / "SKILL.md").exists(),
          r.stderr[-300:])
    r = run("metrics", "--json")
    check("ian metrics", r.returncode == 0 and json.loads(r.stdout)["totals"]["sent"] >= 3)

    from starlette.testclient import TestClient

    from ian.container import tasks
    from ian.interfaces.web.app import TOKEN, create_app

    ts = tasks()
    ws = ts.create_workspace("Smoke")
    from ian.application.tasks import AssignmentSpec

    task = ts.run(ts.create_task(ws.id, "T", "brief", [AssignmentSpec("fake", "A")]).id)
    check("task handed to a detached worker", task.assignments[0].pid != os.getpid())
    deadline = time.time() + 60
    while time.time() < deadline and ts.get(task.id).status != "done":
        time.sleep(0.3)
    check("worker finished the task", ts.get(task.id).status == "done")
    with TestClient(create_app(), base_url="http://127.0.0.1:8765") as c:
        page = c.get("/")
        check("web UI served (static files packaged)",
              page.status_code == 200 and TOKEN in page.text
              and c.get("/static/app.js").status_code == 200)
        check("web API with token", c.get("/api/state", headers={"x-ian-token": TOKEN})
              .status_code == 200)
        check("web UI refuses a non-loopback Host (DNS rebinding)",
              c.get("/", headers={"host": "attacker.example:8765"}).status_code == 400)
    print(f"{ok} checks passed")
    shutil.rmtree(HOME, ignore_errors=True)


if __name__ == "__main__":
    main()
