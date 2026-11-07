"""`ian` command line. Same use cases as the MCP server (via IanService)."""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Annotated, Any

import typer

from ian.domain.errors import IanError
from ian.domain.models import AskRequest, Credentials

app = typer.Typer(no_args_is_help=True, add_completion=False,
                  help="IAN — use your logged-in web AI sessions from the terminal / MCP.")


def _svc():
    from ian.container import service

    return service()


def _run(coro: Any) -> Any:
    try:
        return asyncio.run(coro)
    except IanError as exc:
        typer.secho(f"✗ {exc.code}: {exc.message}", fg="red", err=True)
        if exc.hint:
            typer.secho(f"  → {exc.hint}", fg="yellow", err=True)
        raise typer.Exit(1) from None


def _load_cookie_export(path: Path) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cookies = data.get("cookies", data) if isinstance(data, dict) else data
    out = []
    for c in cookies:
        out.append({"name": c["name"], "value": c["value"], "domain": c.get("domain", ""),
                    "path": c.get("path", "/"),
                    "expires": c.get("expires", c.get("expirationDate", -1)),
                    "secure": c.get("secure", True), "httpOnly": c.get("httpOnly", False)})
    return out


@app.command()
def login(
    provider: str,
    account: Annotated[str, typer.Option(help="Label for this account.")] = "default",
    import_file: Annotated[Path | None, typer.Option(
        "--import", help="Import a cookie export (JSON list, e.g. Firefox Cookie-Editor) "
                         "instead of opening a browser.")] = None,
    borrowed: Annotated[bool, typer.Option(
        help="With --import: another browser/tool still uses this session, so IAN must "
             "never rotate it (it would log that browser out).")] = False,
) -> None:
    """Sign in once. Opens Chrome on a dedicated IAN profile, waits for you to log in,
    stores the session encrypted and closes the browser."""
    svc = _svc()
    info = svc.registry.get(provider).info
    if import_file:
        creds = Credentials(provider=info.id, account=account,
                            cookies=_load_cookie_export(import_file),
                            owner="borrowed" if borrowed else "ian", minted_by="import")
    elif info.login_mode == "plain":
        from ian.infrastructure.browser.cdp import plain_login

        typer.echo(f"Opening a normal browser window for {info.name} (IAN's own profile, no "
                   "automation attached).\nSign in there; when you see your chats, CLOSE the "
                   "window and IAN will pick up the session.")
        creds = _run(plain_login(info, account))
    else:
        from ian.infrastructure.browser.cdp import interactive_login

        typer.echo(f"Opening a dedicated browser window for {info.name}. Sign in there; "
                   "it closes by itself when done.")
        creds = _run(interactive_login(info, account,
                                       on_wait=lambda: typer.echo(".", nl=False)))
        typer.echo()
    svc.vault.save(creds)
    status = _run(svc.provider_status(info.id, account))
    color = "green" if status["session"] == "fresh" else "yellow"
    typer.secho(f"✓ {info.name}/{account}: {status['session']} "
                f"({status.get('detail', '')})", fg=color)


@app.command()
def logout(provider: str, account: str = "default") -> None:
    """Forget a stored session (the dedicated browser profile is kept)."""
    _svc().vault.delete(provider, account)
    typer.echo(f"Removed {provider}/{account}.")


@app.command()
def status(provider: Annotated[str | None, typer.Argument()] = None) -> None:
    """Probe stored sessions live."""
    svc = _svc()
    for pid, account in svc.vault.accounts(provider):
        s = _run(svc.provider_status(pid, account))
        typer.echo(json.dumps(s, ensure_ascii=False))


@app.command()
def providers() -> None:
    """List providers and their capability matrix."""
    for info in _svc().providers():
        caps = ", ".join(f"{c.capability.value}:{c.status.value[:5]}" for c in info.capabilities)
        typer.echo(f"{info.id:10} {info.name:12} {caps}")


@app.command()
def catalog(provider: str, account: str = "default",
            as_json: Annotated[bool, typer.Option("--json")] = False) -> None:
    """Live catalog: models, reasoning levels, tools, assistants, projects."""
    from dataclasses import asdict

    c = _run(_svc().catalog(provider, account))
    if as_json:
        typer.echo(json.dumps(asdict(c), ensure_ascii=False, indent=1))
        return
    typer.secho(f"{c.provider}  plan={c.plan}  default={c.default_model}  via={c.via}",
                bold=True)
    for m in c.models:
        extra = "  ".join(x for x in (f"reasoning={','.join(m.reasoning)}" if m.reasoning
                                      else "", f"tools={','.join(m.tools)}" if m.tools else "",
                                      m.notes) if x)
        typer.echo(f"  {m.id:34} {m.label:22} {extra}")
    for a in c.assistants:
        typer.echo(f"  [{a.kind}] {a.name}  ({a.id})")
    for x in c.projects:
        typer.echo(f"  [project] {x.name}  ({x.id})")
    for n in c.notes:
        typer.secho(f"  note: {n}", fg="bright_black")


@app.command()
def ask(
    provider: str,
    prompt: str,
    conversation: Annotated[str | None, typer.Option("--conversation", "-c")] = None,
    model: Annotated[str | None, typer.Option("--model", "-m")] = None,
    reasoning: Annotated[str | None, typer.Option("--reasoning", "-r")] = None,
    tool: Annotated[list[str] | None, typer.Option("--tool", "-t")] = None,
    assistant: Annotated[str | None, typer.Option("--assistant", "-a")] = None,
    project: Annotated[str | None, typer.Option("--project")] = None,
    file: Annotated[list[Path] | None, typer.Option("--file", "-f")] = None,
    account: str = "default",
    as_json: Annotated[bool, typer.Option("--json")] = False,
) -> None:
    """Send a prompt. Use -c <conversation_id> to continue a thread; see `ian catalog`
    for valid --model/--reasoning/--tool/--assistant/--project values."""
    from ian.domain.models import Attachment

    r = _run(_svc().ask(AskRequest(
        provider, prompt, account=account, conversation_id=conversation, model=model,
        reasoning=reasoning, tools=tuple(tool or ()), assistant=assistant, project=project,
        files=tuple(Attachment(f) for f in file or ()))))
    if as_json:
        typer.echo(json.dumps({"text": r.text, "conversation_id": r.conversation_id,
                               "url": r.url, "rung": r.rung.value, "elapsed_s": r.elapsed_s,
                               "model": r.model, "applied": r.applied,
                               "artifacts": [{"kind": a.kind, "path": str(a.path) if a.path
                                              else None, "url": a.url}
                                             for a in r.artifacts]},
                              ensure_ascii=False))
    else:
        typer.echo(r.text)
        for a in r.artifacts:
            typer.echo(f"[{a.kind}] {a.path or a.url}")
        typer.secho(f"\n[{r.conversation_id} · {r.elapsed_s}s · {r.rung.value}]", fg="bright_black",
                    err=True)


@app.command()
def consult(prompt: str, providers: Annotated[list[str], typer.Option("--provider", "-p")],
            mode: Annotated[str, typer.Option(help="independent | debate | plain")] =
            "independent", words: int = 160) -> None:
    """Independent (blind, neutral, structured) opinions from several providers."""
    if mode == "plain":
        for a in _run(_svc().consult(providers, prompt)):
            typer.secho(f"── {a.provider} ──", bold=True)
            typer.echo(a.result.text if a.result else f"error: {a.error}")
        return
    from ian.application.deliberation import summarize
    from ian.container import deliberation

    positions = _run(deliberation().run(providers, prompt, debate=mode == "debate",
                                        words=words))
    typer.echo(json.dumps({"summary": summarize(positions), "positions": [
        {"provider": p.provider, "initial": p.round1, "final": p.round2, "error": p.error}
        for p in positions]}, ensure_ascii=False, indent=1))


@app.command()
def context(query: Annotated[str | None, typer.Argument()] = None,
            conversation: Annotated[str | None, typer.Option("--conversation", "-c")] = None,
            provider: Annotated[list[str] | None, typer.Option("--provider", "-p")] = None,
            sync: Annotated[bool, typer.Option(help="Force a history sync first.")] = False,
            max_chars: int = 2500) -> None:
    """Search the user's past conversations (all providers) or read excerpts of one."""
    from dataclasses import asdict

    from ian.container import context as ctx_factory

    ctx = ctx_factory()
    if conversation:
        typer.echo(json.dumps(ctx.excerpts(conversation, query, max_chars), ensure_ascii=False,
                              indent=1))
        return
    pids = provider or ctx.history_providers()
    if sync:
        for pid in pids:
            typer.secho(f"sync {pid}: {asdict(_run(ctx.sync(pid)))}", fg="bright_black",
                        err=True)
    else:
        for r in _run(ctx.ensure_fresh(pids)):
            typer.secho(f"sync {r.provider}: {asdict(r)}", fg="bright_black", err=True)
    if query:
        typer.echo(json.dumps([asdict(h) for h in ctx.search(query, pids, max_chars=max_chars)],
                              ensure_ascii=False, indent=1))


@app.command()
def conversations(provider: Annotated[str | None, typer.Argument()] = None,
                  limit: int = 20) -> None:
    """Recent conversations."""
    for c in _svc().list_conversations(provider, limit):
        typer.echo(f"{c.id:40} {c.turns:3}t  {c.title}")


@app.command()
def jobs(job_id: Annotated[str | None, typer.Argument()] = None) -> None:
    """Background jobs started by an MCP client (status / result)."""
    from ian.container import jobs as runner

    store = runner().store
    if job_id:
        job = store.get(job_id)
        from dataclasses import asdict

        typer.echo(json.dumps(asdict(job) if job else {"error": "not found"},
                              ensure_ascii=False, indent=1, default=str))
        return
    for j in store.recent(20):
        typer.echo(f"{j.id}  {j.status:11} {j.provider:8} {j.prompt[:60]}")


@app.command()
def metrics(hours: Annotated[float, typer.Option(help="Window in hours.")] = 24,
            as_json: Annotated[bool, typer.Option("--json")] = False,
            prune_days: Annotated[int | None, typer.Option(
                "--prune-days", help="Delete turn records older than N days (turns of "
                                     "existing tasks are kept). Nothing is pruned "
                                     "automatically.")] = None) -> None:
    """Measured latency, success, errors and health per provider/model (from real turns)."""
    from ian.container import metrics as metrics_service
    from ian.container import workspace_repo

    if prune_days is not None:
        import time as _time

        n = workspace_repo().prune_turns(_time.time() - max(prune_days, 1) * 86400)
        typer.echo(f"Pruned {n} turn record(s) older than {max(prune_days, 1)} days.")
        return

    rep = metrics_service().report(hours)
    if as_json:
        typer.echo(json.dumps(rep, ensure_ascii=False, indent=2))
        return
    t = rep["totals"]
    if not t["turns"]:
        typer.echo(f"No turns in the last {hours:g} h.")
        return
    rate = "-" if t["success_rate"] is None else f"{t['success_rate']:.0%}"
    typer.echo(f"Last {hours:g} h: {t['sent']} sent, {t['failed']} failed, "
               f"{t['cached']} from cache, success {rate}")

    def s(v: float | None) -> str:
        return "-" if v is None else f"{v:.1f}s"

    typer.echo(f"\n{'provider':10} {'health':9} {'n':>4} {'ok%':>5} {'p50':>7} {'p95':>7}  "
               "errors")
    for m in rep["providers"]:
        lat, sr = m["latency"], m["success_rate"]
        errs = ", ".join(f"{k}x{v}" for k, v in m["errors"].items()) or "-"
        typer.echo(f"{m['provider']:10} {m['health']:9} {lat['n']:>4} "
                   f"{'-' if sr is None else f'{sr:.0%}':>5} {s(lat['p50']):>7} "
                   f"{s(lat['p95']):>7}  {errs}")
        for model, ls in m["models"].items():
            typer.echo(f"  {model[:18]:18} {ls['n']:>4} {'':>5} {s(ls['p50']):>7} "
                       f"{s(ls['p95']):>7}")
    typer.echo("\np95 needs >= 5 samples; cached answers are excluded from latency.")


@app.command()
def ui(port: int = 8765, no_browser: Annotated[bool, typer.Option("--no-browser")] = False
       ) -> None:
    """Open the web workspace (tasks across several AIs). Local only (127.0.0.1)."""
    from ian.interfaces.web.app import serve

    serve(port=port, open_browser=not no_browser)


@app.command()
def tasks(workspace: Annotated[str | None, typer.Argument()] = None) -> None:
    """Workspaces, or the tasks of one workspace (same data as the web UI and MCP)."""
    from ian.container import tasks as task_service

    ts = task_service()
    if not workspace:
        for w in ts.workspaces():
            typer.echo(f"{w.id}  {w.name}")
        return
    for t in ts.repo.tasks(workspace):
        providers = ", ".join(f"{a.provider}:{a.status}" for a in t.assignments)
        typer.echo(f"{t.id}  {t.status:8} {t.title[:50]:50} {providers}")


@app.command(hidden=True)
def worker(order_ids: list[str]) -> None:
    """Execute stored task work orders (started by the UI/MCP; not for direct use)."""
    from ian.container import job_worker, task_worker, workspace_repo

    orders = workspace_repo().load_orders(order_ids)
    jobs_ = [o for o in orders if o.get("kind") == "job"]
    task_ids = [o["id"] for o in orders if o.get("kind") != "job"]

    async def main() -> None:
        await asyncio.gather(task_worker().run_orders(task_ids), job_worker().run_orders(jobs_))

    asyncio.run(main())


@app.command()
def mcp() -> None:
    """Run the MCP server on stdio (what agents launch)."""
    from ian.interfaces.mcp_server import run

    run()


@app.command()
def install(client: Annotated[str, typer.Argument(
        help="claude | codex | opencode | gemini | skill")],
            apply: Annotated[bool, typer.Option(help="Run the command instead of "
                                                     "printing it.")] = False) -> None:
    """Register IAN as an MCP server in an agent CLI."""
    server = mcp_command()
    cmds = {
        "claude": ["claude", "mcp", "add", "-s", "user", "ian", "--", *server],
        "codex": ["codex", "mcp", "add", "ian", "--", *server],
        "gemini": ["gemini", "mcp", "add", "ian", *server],
    }
    if client == "skill":
        from importlib.resources import files

        skill = files("ian") / "skills" / "ian" / "SKILL.md"  # shipped inside the package
        dst = Path.home() / ".claude" / "skills" / "ian"
        if not apply:
            typer.echo(f"copy the IAN skill -> {dst}   (re-run with --apply to do it)")
            return
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "SKILL.md").write_text(skill.read_text(encoding="utf-8"), encoding="utf-8")
        typer.echo(f"installed skill at {dst}")
        return
    if client == "opencode":
        typer.echo(json.dumps({"mcp": {"ian": {"type": "local", "command": server}}},
                              indent=2))
        typer.echo("↑ merge into ~/.config/opencode/opencode.json")
        return
    if client not in cmds:
        raise typer.BadParameter(f"unknown client {client}")
    if apply:
        import subprocess

        raise typer.Exit(subprocess.call(cmds[client]))
    typer.echo(" ".join(f'"{c}"' if " " in c else c for c in cmds[client]))


def mcp_command() -> list[str]:
    """How an agent should start IAN's MCP server, durably, on this machine.

    - run through `uvx` (ephemeral environment in uv's cache): that path disappears, so
      register `uvx --from ian-mcp ian mcp`;
    - installed (`pip`, `pipx`, `uv tool`): the `ian` executable on PATH;
    - otherwise this interpreter, as separate arguments.
    """
    exe = shutil.which("ian")
    here = sys.executable.replace("\\", "/").lower()
    in_uv_cache = any(m in here for m in ("/.cache/uv/", "/uv/cache/", "/archive-v0/"))
    if in_uv_cache and shutil.which("uvx"):
        return ["uvx", "--from", "ian-mcp", "ian", "mcp"]
    if exe:
        return [exe, "mcp"]
    return [sys.executable, "-m", "ian", "mcp"]


def main() -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure:
            reconfigure(encoding="utf-8", errors="replace")
    app()


if __name__ == "__main__":
    main()
