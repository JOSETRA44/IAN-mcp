"""Composition root: the one place that knows concrete classes and wires them up."""

from __future__ import annotations

import os
from functools import cache

from ian.application.context import ContextService
from ian.application.deliberation import Deliberation
from ian.application.jobs import JobRunner
from ian.application.metrics import MetricsService
from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.application.tasks import TaskService
from ian.infrastructure import paths
from ian.infrastructure.browser.cdp import CdpMinter
from ian.infrastructure.persistence.answer_cache import SqliteAnswerCache
from ian.infrastructure.persistence.context_index import SqliteContextIndex
from ian.infrastructure.persistence.job_store import SqliteJobStore
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.infrastructure.persistence.workspace_repo import SqliteWorkspaceRepo
from ian.infrastructure.security.vault import EncryptedFileVault


@cache
def context() -> ContextService:
    ctx = ContextService(service(), SqliteContextIndex(paths.db_path()))
    service().on_answer.append(ctx.record)  # local capture of every IAN turn
    return ctx


@cache
def deliberation() -> Deliberation:
    return Deliberation(service())


@cache
def workspace_repo() -> SqliteWorkspaceRepo:
    return SqliteWorkspaceRepo(paths.db_path())


@cache
def metrics() -> MetricsService:
    return MetricsService(workspace_repo())


@cache
def tasks() -> TaskService:
    """Task work runs in detached `ian worker` processes so it survives the UI server and
    the agent's MCP process. IAN_TASKS_INPROCESS=1 keeps it in this process."""
    from ian.infrastructure.process import spawn_worker

    inprocess = os.environ.get("IAN_TASKS_INPROCESS") == "1"
    return TaskService(service(), workspace_repo(), context(),
                       spawner=None if inprocess else spawn_worker)


@cache
def task_worker() -> TaskService:
    """What `ian worker` uses: executes orders here, never spawns further."""
    return TaskService(service(), workspace_repo(), context())


@cache
def jobs() -> JobRunner:
    from ian.infrastructure.process import spawn_worker

    inprocess = os.environ.get("IAN_TASKS_INPROCESS") == "1"
    return JobRunner(SqliteJobStore(paths.db_path()), service().ask,
                     spawner=None if inprocess else spawn_worker, orders=workspace_repo())


@cache
def job_worker() -> JobRunner:
    return JobRunner(SqliteJobStore(paths.db_path()), service().ask, orders=workspace_repo())


@cache
def service() -> IanService:
    registry = ProviderRegistry.discover(include_fake=os.environ.get("IAN_ENABLE_FAKE") == "1")
    ttl = float(os.environ.get("IAN_CACHE_TTL_S", 6 * 3600))
    return IanService(registry, EncryptedFileVault(), SqliteConversationRepo(), CdpMinter(),
                      turn_log=workspace_repo(),
                      answer_cache=SqliteAnswerCache(paths.db_path()) if ttl > 0 else None,
                      cache_ttl_s=ttl)
