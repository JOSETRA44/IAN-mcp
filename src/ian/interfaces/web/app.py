"""Web interface (Starlette). Thin: translates HTTP to TaskService / ContextService / catalog
calls and serialises results. No task logic lives here — the MCP tools and the CLI call the
same application services.

Security: binds to loopback only; every /api call must carry the per-process token that is
injected into the served page (another site in the browser cannot read it, so it cannot
spend the user's web-plan quota); artifacts are served only from IAN's artifacts folder.
Requests whose Host is not a loopback name are refused: with DNS rebinding a hostile page
on attacker.example re-resolves its own name to 127.0.0.1, becomes same-origin with this
server, and could otherwise read the token from `/` and drive the API.
"""

from __future__ import annotations

import secrets
from dataclasses import asdict
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.types import ASGIApp, Receive, Scope, Send

from ian.application.tasks import AssignmentSpec
from ian.container import context, metrics, service, tasks
from ian.domain.errors import IanError
from ian.domain.models import Task
from ian.infrastructure import paths
from ian.infrastructure.security.redact import redact

STATIC = Path(__file__).with_name("static")
TOKEN = secrets.token_urlsafe(24)


def task_view(task: Task, *, with_trace: bool = False) -> dict[str, Any]:
    d = asdict(task)
    d["status"] = task.status
    if with_trace:
        d["trace"] = tasks().trace(task.id)
    return d


def _err(exc: IanError, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": {k: (redact(v) if isinstance(v, str) else v)
                                   for k, v in exc.to_dict().items()}}, status_code=status)


async def _body(request: Request) -> dict[str, Any]:
    try:
        data = await request.json()
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _authorized(request: Request) -> bool:
    return secrets.compare_digest(request.headers.get("x-ian-token", ""), TOKEN)


def api(handler):
    async def wrapped(request: Request) -> Response:
        if not _authorized(request):
            return JSONResponse({"error": {"code": "forbidden"}}, status_code=403)
        try:
            return JSONResponse(await handler(request))
        except IanError as exc:
            return _err(exc)
    return wrapped


# ---- handlers ------------------------------------------------------------------------


async def index(_: Request) -> HTMLResponse:
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("__IAN_TOKEN__", TOKEN))


@api
async def state(_: Request) -> dict[str, Any]:
    svc = service()
    logged = {p for p, _ in svc.vault.accounts()}
    health = metrics().compact(hours=24)
    return {
        "providers": [{"id": i.id, "name": i.name, "logged_in": i.id in logged,
                       "capabilities": {c.capability.value: c.status.value
                                        for c in i.capabilities},
                       "health": health.get(i.id, {"health": "unknown"})}
                      for i in svc.providers()],
        "workspaces": [asdict(w) for w in tasks().workspaces()],
    }


@api
async def create_workspace(request: Request) -> dict[str, Any]:
    body = await _body(request)
    return asdict(tasks().create_workspace(str(body.get("name", "")),
                                           str(body.get("description", ""))))


@api
async def workspace_tasks(request: Request) -> dict[str, Any]:
    ws_id = request.path_params["ws_id"]
    archived = request.query_params.get("archived") == "1"
    return {"tasks": [{"id": t.id, "title": t.title, "status": t.status,
                       "updated_at": t.updated_at, "archived": t.archived,
                       "providers": [a.provider for a in t.assignments]}
                      for t in tasks().repo.tasks(ws_id, archived=archived)]}


@api
async def create_task(request: Request) -> dict[str, Any]:
    body = await _body(request)
    specs = [AssignmentSpec(provider=str(a.get("provider", "")),
                            approach=str(a.get("approach") or "General"),
                            model=a.get("model") or None, reasoning=a.get("reasoning") or None,
                            tools=tuple(a.get("tools") or ()))
             for a in body.get("assignments") or [] if isinstance(a, dict)]
    task = tasks().create_task(str(body.get("workspace_id", "")), str(body.get("title", "")),
                               str(body.get("brief", "")), specs,
                               tuple(body.get("context_from") or ()))
    if body.get("run", True):
        task = tasks().run(task.id, origin="ui")
    return task_view(task)


@api
async def get_task(request: Request) -> dict[str, Any]:
    return task_view(tasks().get(request.path_params["task_id"]), with_trace=True)


@api
async def run_task(request: Request) -> dict[str, Any]:
    return task_view(tasks().run(request.path_params["task_id"], origin="ui"))


@api
async def continue_assignment(request: Request) -> dict[str, Any]:
    body = await _body(request)
    return task_view(tasks().continue_assignment(
        request.path_params["task_id"], request.path_params["asg_id"],
        str(body.get("prompt", "")), origin="ui"))


@api
async def rerun(request: Request) -> dict[str, Any]:
    return task_view(tasks().rerun(request.path_params["task_id"],
                                   request.path_params["asg_id"], origin="ui"))


@api
async def judge(request: Request) -> dict[str, Any]:
    body = await _body(request)
    verdict = body.get("verdict")
    return task_view(tasks().judge(request.path_params["task_id"],
                                   request.path_params["asg_id"],
                                   str(verdict) if verdict else None))


@api
async def archive(request: Request) -> dict[str, Any]:
    body = await _body(request)
    return task_view(tasks().archive(request.path_params["task_id"],
                                     bool(body.get("archived", True))))


@api
async def delete_task(request: Request) -> dict[str, Any]:
    tasks().delete(request.path_params["task_id"])
    return {"deleted": request.path_params["task_id"]}


@api
async def review(request: Request) -> dict[str, Any]:
    return task_view(tasks().cross_review(request.path_params["task_id"], origin="ui"))


@api
async def synthesize(request: Request) -> dict[str, Any]:
    body = await _body(request)
    return task_view(tasks().synthesize(request.path_params["task_id"],
                                        str(body.get("provider", "")), origin="ui"))


@api
async def search_context(request: Request) -> dict[str, Any]:
    q = request.query_params.get("q", "").strip()
    if not q:
        return {"results": []}
    ctx = context()
    pids = ctx.history_providers()
    await ctx.ensure_fresh(pids)
    return {"results": [asdict(h) for h in ctx.search(q, pids, max_chars=2500)]}


@api
async def catalog(request: Request) -> dict[str, Any]:
    c = await service().catalog(request.path_params["provider"])
    return asdict(c)


@api
async def get_metrics(request: Request) -> dict[str, Any]:
    try:
        hours = min(max(float(request.query_params.get("hours", 24)), 1), 24 * 90)
    except ValueError:
        hours = 24
    return metrics().report(hours)


@api
async def review_queue(_: Request) -> dict[str, Any]:
    items = tasks().review_queue(50)
    return {"total": len(items), "items": items}


async def artifact(request: Request) -> Response:
    if not _authorized(request) and request.query_params.get("t") != TOKEN:
        return Response(status_code=403)
    root = paths.artifacts_dir().resolve()
    target = Path(request.query_params.get("path", "")).resolve()
    if root not in target.parents or not target.is_file():  # no path traversal
        return Response(status_code=404)
    return FileResponse(target)


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _host_name(header: str) -> str:
    """Host header → bare name: "127.0.0.1:8765" → "127.0.0.1", "[::1]:8765" → "::1"."""
    header = header.strip().lower()
    if header.startswith("["):
        return header[1:header.find("]")] if "]" in header else ""
    return header.rsplit(":", 1)[0] if header.count(":") == 1 else header


class LoopbackHostOnly:
    """Reject any request whose Host header is not a loopback name (DNS rebinding)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            host = next((v.decode("latin-1") for k, v in scope.get("headers", [])
                         if k == b"host"), "")
            if _host_name(host) not in LOOPBACK_HOSTS:
                if scope["type"] == "http":
                    await Response("Invalid host", status_code=400)(scope, receive, send)
                return
        await self.app(scope, receive, send)


def create_app() -> Starlette:
    return Starlette(middleware=[Middleware(LoopbackHostOnly)], routes=[
        Route("/", index),
        Route("/api/state", state),
        Route("/api/workspaces", create_workspace, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/tasks", workspace_tasks),
        Route("/api/tasks", create_task, methods=["POST"]),
        Route("/api/tasks/{task_id}", get_task),
        Route("/api/tasks/{task_id}", delete_task, methods=["DELETE"]),
        Route("/api/tasks/{task_id}/archive", archive, methods=["POST"]),
        Route("/api/tasks/{task_id}/assignments/{asg_id}/rerun", rerun, methods=["POST"]),
        Route("/api/tasks/{task_id}/assignments/{asg_id}/verdict", judge, methods=["POST"]),
        Route("/api/tasks/{task_id}/run", run_task, methods=["POST"]),
        Route("/api/tasks/{task_id}/assignments/{asg_id}/continue", continue_assignment,
              methods=["POST"]),
        Route("/api/tasks/{task_id}/review", review, methods=["POST"]),
        Route("/api/tasks/{task_id}/synthesize", synthesize, methods=["POST"]),
        Route("/api/context", search_context),
        Route("/api/catalog/{provider}", catalog),
        Route("/api/metrics", get_metrics),
        Route("/api/review", review_queue),
        Route("/artifact", artifact),
        Mount("/static", app=StaticFiles(directory=STATIC), name="static"),
    ])


def serve(host: str = "127.0.0.1", port: int = 8765, open_browser: bool = True) -> None:
    import threading
    import webbrowser

    import uvicorn

    if host not in ("127.0.0.1", "localhost", "::1"):
        raise SystemExit("IAN's UI only binds to loopback.")
    url = f"http://{host}:{port}/"
    if open_browser:
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    print(f"IAN UI on {url}  (Ctrl+C to stop)")
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
