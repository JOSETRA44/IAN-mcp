"""Composition root: the one place that knows concrete classes and wires them up."""

from __future__ import annotations

import os
from functools import cache

from ian.application.jobs import JobRunner
from ian.application.registry import ProviderRegistry
from ian.application.service import IanService
from ian.infrastructure import paths
from ian.infrastructure.browser.cdp import CdpMinter
from ian.infrastructure.persistence.job_store import SqliteJobStore
from ian.infrastructure.persistence.sqlite_repo import SqliteConversationRepo
from ian.infrastructure.security.vault import EncryptedFileVault


@cache
def jobs() -> JobRunner:
    return JobRunner(SqliteJobStore(paths.db_path()), service().ask)


@cache
def service() -> IanService:
    registry = ProviderRegistry.discover(include_fake=os.environ.get("IAN_ENABLE_FAKE") == "1")
    return IanService(registry, EncryptedFileVault(), SqliteConversationRepo(), CdpMinter())
