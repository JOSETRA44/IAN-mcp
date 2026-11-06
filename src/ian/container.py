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
    return TaskService(service(), workspace_repo(), context())


@cache
def jobs() -> JobRunner:
    return JobRunner(SqliteJobStore(paths.db_path()), service().ask)


@cache
def service() -> IanService:
    registry = ProviderRegistry.discover(include_fake=os.environ.get("IAN_ENABLE_FAKE") == "1")
    ttl = float(os.environ.get("IAN_CACHE_TTL_S", 6 * 3600))
    return IanService(registry, EncryptedFileVault(), SqliteConversationRepo(), CdpMinter(),
                      turn_log=workspace_repo(),
                      answer_cache=SqliteAnswerCache(paths.db_path()) if ttl > 0 else None,
                      cache_ttl_s=ttl)
