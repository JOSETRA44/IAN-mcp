"""Domain entities. Pure data: no I/O, no framework imports.

Everything IAN knows about a web AI is expressed here so that use cases, policies and
interfaces (MCP, CLI) never depend on a concrete provider.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import Any


class Capability(StrEnum):
    CHAT = "chat"  # send a prompt, get text back
    CONVERSATION = "conversation"  # continue an existing thread
    STREAMING = "streaming"
    FILES = "files"  # attach files for analysis
    IMAGE_GENERATION = "image_generation"
    VIDEO_GENERATION = "video_generation"
    WEB_SEARCH = "web_search"
    DEEP_RESEARCH = "deep_research"
    MODEL_SELECTION = "model_selection"


class Rung(StrEnum):
    """How a request reaches the service — the transport ladder (see ADR-0002).

    Ordered cheapest first. A provider declares which rungs it supports per capability;
    the runtime starts at the lowest and escalates only on typed evidence.
    """

    HTTP = "http"  # direct HTTP with impersonated TLS; no browser at all
    MINT = "mint"  # headless browser for seconds to re-mint tokens, then closed
    PAGE = "page"  # execute inside a live page (device-bound or browser-only anti-bot)


class CapabilityStatus(StrEnum):
    VERIFIED = "verified"  # passed a live probe (see `ian verify`)
    EXPERIMENTAL = "experimental"  # implemented, not yet live-verified
    UNSUPPORTED = "unsupported"


@dataclass(frozen=True, slots=True)
class CapabilitySpec:
    capability: Capability
    status: CapabilityStatus
    rungs: tuple[Rung, ...] = (Rung.HTTP,)
    verified_at: str | None = None  # ISO date of the last passing live probe
    notes: str = ""


@dataclass(frozen=True, slots=True)
class ProviderInfo:
    id: str  # stable slug, e.g. "gemini"
    name: str
    home_url: str
    capabilities: tuple[CapabilitySpec, ...]
    login_url: str
    notes: str = ""
    # Cookie names whose presence proves a signed-in session (login/mint completion).
    auth_cookies: tuple[str, ...] = ()
    # How `ian login` runs (docs/research/2026-11-05-login-rejection.md):
    #  "devtools" — DevTools-launched dedicated profile, session read live (Google accepts
    #               this launch configuration; verified for Gemini);
    #  "plain"    — completely normal browser, no debugging at all while the human signs in;
    #               the session is read from the profile afterwards. For services whose
    #               sign-in rejects DevTools-controlled browsers (claude.ai: "browser not
    #               verified", 2026-11-05).
    login_mode: str = "devtools"

    def spec(self, capability: Capability) -> CapabilitySpec | None:
        return next((c for c in self.capabilities if c.capability == capability), None)

    def supports(self, capability: Capability) -> bool:
        spec = self.spec(capability)
        return spec is not None and spec.status != CapabilityStatus.UNSUPPORTED


class SessionState(StrEnum):
    """Lifecycle of an account's session (ADR-0003)."""

    MISSING = "missing"  # never logged in
    FRESH = "fresh"  # usable over HTTP
    STALE = "stale"  # HTTP refresh expected to fix it
    NEEDS_MINT = "needs_mint"  # needs a short headless browser pass
    NEEDS_USER = "needs_user"  # only an interactive login can fix it


@dataclass(slots=True)
class Credentials:
    """Opaque auth material for one provider account. Never logged, never in paths."""

    provider: str
    account: str  # label chosen by the user ("default", an email, ...)
    cookies: list[dict[str, Any]] = field(default_factory=list)
    tokens: dict[str, str] = field(default_factory=dict)  # page tokens, bearer, etc.
    owner: str = "ian"  # "ian" = IAN may rotate; "borrowed" = someone else owns rotation
    minted_by: str = "unknown"  # "cdp-chrome", "firefox", "import", ... (see S1 spike)
    updated_at: float = 0.0


@dataclass(frozen=True, slots=True)
class Attachment:
    path: Path
    mime: str | None = None


@dataclass(frozen=True, slots=True)
class Artifact:
    kind: str  # "image" | "video" | "file"
    path: Path | None = None  # local copy, when downloaded
    url: str | None = None  # remote URL (may need the session to fetch)
    mime: str | None = None


@dataclass(frozen=True, slots=True)
class AskRequest:
    provider: str
    prompt: str
    account: str = "default"
    conversation_id: str | None = None  # None = new conversation
    files: tuple[Attachment, ...] = ()
    model: str | None = None  # an id from the provider's live catalog
    reasoning: str | None = None  # a value the catalog lists for that model
    tools: tuple[str, ...] = ()  # e.g. "web_search", "deep_research", "image_generation"
    assistant: str | None = None  # GPT / Gem / style id from the catalog
    project: str | None = None  # project id from the catalog
    mode: str = "chat"

    def options(self) -> dict[str, object]:
        """Only the options the caller actually set (for validation and reporting)."""
        return {k: v for k, v in (("model", self.model), ("reasoning", self.reasoning),
                                  ("tools", self.tools), ("assistant", self.assistant),
                                  ("project", self.project)) if v}


@dataclass(slots=True)
class AskResult:
    provider: str
    text: str
    conversation_id: str
    model: str | None = None
    url: str | None = None
    artifacts: list[Artifact] = field(default_factory=list)
    rung: Rung = Rung.HTTP
    elapsed_s: float = 0.0
    # What the service itself reports it used (model slug, search ran, ...): evidence that
    # requested options were honoured, never an echo of the request.
    applied: dict[str, object] = field(default_factory=dict)


@dataclass(slots=True)
class Conversation:
    """IAN's local index of a provider conversation.

    `state` holds whatever the provider needs to continue the thread (for Gemini: the
    cid/rid/rcid triple and context token). It is provider-private and opaque here.
    """

    id: str  # IAN id, stable across providers: "<provider>:<native id>"
    provider: str
    account: str
    title: str
    state: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    turns: int = 0


# ---- live catalog: what an account can actually use right now -----------------------


@dataclass(frozen=True, slots=True)
class ModelOption:
    id: str  # what to pass as `model`
    label: str
    reasoning: tuple[str, ...] = ()  # accepted `reasoning` values for this model
    tools: tuple[str, ...] = ()  # tools the service enables for this model
    available: bool = True
    notes: str = ""


@dataclass(frozen=True, slots=True)
class NamedItem:
    """A custom assistant (GPT, Gem, style) or a project the account owns or pinned."""

    id: str
    name: str
    kind: str


@dataclass(slots=True)
class Catalog:
    provider: str
    via: str  # "http" | "page" — how the catalog was read
    plan: str | None = None
    default_model: str | None = None
    models: list[ModelOption] = field(default_factory=list)
    tools: list[str] = field(default_factory=list)
    assistants: list[NamedItem] = field(default_factory=list)
    projects: list[NamedItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


# ---- conversation history as context ------------------------------------------------


@dataclass(frozen=True, slots=True)
class RemoteConversation:
    """A conversation as listed by the provider (the user's own chats included)."""

    provider: str
    native_id: str
    title: str
    updated_at: float  # epoch seconds, as reported by the provider

    @property
    def conversation_id(self) -> str:
        return f"{self.provider}:{self.native_id}"


@dataclass(frozen=True, slots=True)
class TranscriptMessage:
    role: str  # "user" | "assistant"
    text: str
    created_at: float | None = None
