"""Ports: the interfaces the application needs from the outside world.

Infrastructure and providers implement these; use cases depend only on them
(Clean Architecture dependency rule: arrows point inward).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol, runtime_checkable

from ian.domain.models import (
    AskRequest,
    AskResult,
    Assignment,
    Catalog,
    Conversation,
    Credentials,
    ProviderInfo,
    RemoteConversation,
    Task,
    TranscriptMessage,
    TurnRecord,
    Workspace,
)


@runtime_checkable
class ProviderAdapter(Protocol):
    """One web AI. Implementations live in `ian.providers.<id>`.

    An adapter is stateless with respect to accounts: credentials and the conversation's
    provider-private state are passed in, and updated credentials (rotated cookies,
    refreshed page tokens) are written back through the `CredentialVault` it was given.
    """

    info: ProviderInfo

    async def ask(
        self, request: AskRequest, creds: Credentials, conversation: Conversation | None
    ) -> tuple[AskResult, dict[str, Any]]:
        """Send one turn. Returns the result and the conversation state to persist."""
        ...

    async def check_session(self, creds: Credentials) -> str:
        """Cheap authenticated probe. Returns a short human-readable status or raises."""
        ...


@runtime_checkable
class CatalogAdapter(Protocol):
    """Optional: live discovery of models, reasoning levels, tools, assistants, projects."""

    async def catalog(self, creds: Credentials) -> Catalog: ...


@runtime_checkable
class HistoryAdapter(Protocol):
    """Optional, READ-ONLY access to the account's conversations (IAN never writes here)."""

    async def list_history(self, creds: Credentials, limit: int) -> list[RemoteConversation]: ...

    async def read_history(self, creds: Credentials,
                           native_id: str) -> list[TranscriptMessage]: ...


class StreamingAdapter(ProviderAdapter, Protocol):
    def ask_stream(
        self, request: AskRequest, creds: Credentials, conversation: Conversation | None
    ) -> AsyncIterator[str]: ...


class CredentialVault(Protocol):
    def load(self, provider: str, account: str) -> Credentials | None: ...
    def save(self, creds: Credentials) -> None: ...
    def delete(self, provider: str, account: str) -> None: ...
    def accounts(self, provider: str | None = None) -> list[tuple[str, str]]: ...

    def lock(self, provider: str, account: str) -> AbstractAsyncContextManager[None]:
        """Exclusive across processes: only one turn/rotation per account at a time."""
        ...


class ConversationRepo(Protocol):
    def get(self, conversation_id: str) -> Conversation | None: ...
    def save(self, conversation: Conversation) -> None: ...
    def list(self, provider: str | None = None, limit: int = 20) -> list[Conversation]: ...


class SessionMinter(Protocol):
    """The `mint` rung: re-issue credentials with a short-lived headless browser pass
    over the account's dedicated IAN profile. Returns fresh credentials or raises
    NeedsUser when only an interactive login can help."""

    def available(self, provider: str, account: str) -> bool: ...

    async def mint(self, info: ProviderInfo, creds: Credentials) -> Credentials: ...


class AnswerCache(Protocol):
    def get(self, key: str, max_age_s: float) -> tuple[dict[str, Any], float] | None: ...
    def put(self, key: str, provider: str, result: dict[str, Any]) -> None: ...


class TurnLog(Protocol):
    """Audit trail: one row per turn IAN sends, with its trace."""

    def start(self, record: TurnRecord) -> None: ...
    def finish(self, record: TurnRecord) -> None: ...
    def for_task(self, task_id: str) -> list[TurnRecord]: ...
    def for_conversation(self, conversation_id: str) -> list[TurnRecord]: ...
    def turns_since(self, since: float) -> list[TurnRecord]: ...


class WorkspaceRepo(Protocol):
    def save_workspace(self, ws: Workspace) -> None: ...
    def workspaces(self) -> list[Workspace]: ...
    def workspace(self, ws_id: str) -> Workspace | None: ...
    def save_task(self, task: Task) -> None: ...
    def task(self, task_id: str) -> Task | None: ...
    def tasks(self, ws_id: str, archived: bool = False) -> list[Task]: ...
    def delete_task(self, task_id: str) -> None: ...
    def unrated(self, limit: int = 50) -> list[dict]: ...
    def save_assignment(self, task_id: str, a: Assignment) -> None: ...
    def save_synthesis(self, task_id: str, synthesis: dict) -> None: ...
    def set_archived(self, task_id: str, archived: bool) -> None: ...
    def save_orders(self, orders: list[dict]) -> None: ...
    def load_orders(self, ids: list[str]) -> list[dict]: ...
    def delete_orders(self, ids: list[str]) -> None: ...


class Clock(Protocol):
    def now(self) -> float: ...
