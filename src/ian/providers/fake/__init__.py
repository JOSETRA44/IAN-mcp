"""Deterministic in-memory provider for tests and for trying IAN without any account.

Enable with IAN_ENABLE_FAKE=1. It exercises the whole pipeline (vault, locks,
conversations, recovery policy) without touching the network.
"""

from __future__ import annotations

import uuid
from typing import Any

from ian.domain.errors import SessionStale
from ian.domain.models import (
    AskRequest,
    AskResult,
    Capability,
    CapabilitySpec,
    CapabilityStatus,
    Conversation,
    Credentials,
    ProviderInfo,
)

INFO = ProviderInfo(
    id="fake", name="Fake AI", home_url="about:blank", login_url="about:blank",
    capabilities=(
        CapabilitySpec(Capability.CHAT, CapabilityStatus.VERIFIED),
        CapabilitySpec(Capability.CONVERSATION, CapabilityStatus.VERIFIED),
        CapabilitySpec(Capability.FILES, CapabilityStatus.VERIFIED),
    ),
)


class FakeAdapter:
    info = INFO
    # Accepts every option so tests can exercise the service's generic paths.
    ACCEPTS = frozenset({"model", "reasoning", "tools", "assistant", "project"})

    def __init__(self, fail_first: int = 0):
        self.fail_first = fail_first  # simulate N stale-session failures
        self.calls = 0

    async def check_session(self, creds: Credentials) -> str:
        return "always fresh"

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        self.calls += 1
        if self.calls <= self.fail_first:
            raise SessionStale("fake stale session", provider="fake")
        turn = (conversation.state.get("turn", 0) if conversation else 0) + 1
        # Unique per thread, like a real service: a per-process counter made every
        # `ian worker` start again at "c1" and merge unrelated threads in the index.
        native = conversation.id.split(":", 1)[1] if conversation else f"c{uuid.uuid4().hex[:8]}"
        result = AskResult(provider="fake", text=f"echo#{turn}: {request.prompt}",
                           conversation_id=f"fake:{native}")
        return result, {"turn": turn}


def provider() -> FakeAdapter:
    return FakeAdapter()
