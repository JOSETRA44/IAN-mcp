"""ChatGPT (chatgpt.com) over HTTP — session and read operations only.

Measured 2026-11-05 with an IAN-owned session (docs/research/2026-11-05-chatgpt-http.md):
- pure HTTP works for /api/auth/session, /backend-api/me and conversation listing/reading;
- sending a message is gated by `sentinel/chat-requirements`, which demands proof-of-work,
  a Turnstile token and a browser-telemetry snapshot ("so"); without them the server
  answers 403 "Unusual activity has been detected from your device".
IAN does not forge those proofs, so CHAT is unsupported here by design, not by omission.
"""

from __future__ import annotations

from typing import Any

from ian.domain.errors import CapabilityUnsupported, NeedsUser, UpstreamError
from ian.domain.models import (
    AskRequest,
    AskResult,
    Capability,
    CapabilitySpec,
    CapabilityStatus,
    Conversation,
    Credentials,
    ProviderInfo,
    Rung,
)
from ian.providers._sdk.web import WebSession

BASE = "https://chatgpt.com"
_U = CapabilityStatus.UNSUPPORTED
WHY_NO_SEND = ("ChatGPT web gates every message behind proof-of-work, Turnstile and a "
               "browser-telemetry snapshot; IAN does not forge those.")

INFO = ProviderInfo(
    id="chatgpt",
    name="ChatGPT",
    home_url=f"{BASE}/",
    login_url=f"{BASE}/auth/login",
    auth_cookies=("__Secure-next-auth.session-token*",),
    login_mode="plain",
    capabilities=(
        CapabilitySpec(Capability.CHAT, _U, (Rung.HTTP,), notes=WHY_NO_SEND),
        CapabilitySpec(Capability.CONVERSATION, _U, (Rung.HTTP,), notes=WHY_NO_SEND),
    ),
    notes="Session check and conversation reading work over HTTP; sending does not.",
)
HEADERS = {"Origin": BASE, "Referer": f"{BASE}/", "Accept": "application/json"}


class ChatGPTAdapter:
    info = INFO

    async def _token(self, s: WebSession) -> str:
        r = await s.request("GET", f"{BASE}/api/auth/session")
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            raise UpstreamError(f"ChatGPT session endpoint returned HTTP {r.status_code}",
                                provider=INFO.id)
        token = r.json().get("accessToken")
        if not token:
            raise NeedsUser("The ChatGPT session is signed out.",
                            hint="Ask the user to run `ian login chatgpt`.", provider=INFO.id)
        return token

    async def check_session(self, creds: Credentials) -> str:
        async with WebSession(creds, INFO.name, ("chatgpt.com",), headers=HEADERS) as s:
            token = await self._token(s)
            r = await s.request("GET", f"{BASE}/backend-api/me",
                                headers={"Authorization": f"Bearer {token}"})
        if r.status_code != 200:
            raise UpstreamError(f"ChatGPT /me returned HTTP {r.status_code}", provider=INFO.id)
        return "authenticated over HTTP (read-only: sending is not supported)"

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        raise CapabilityUnsupported(
            f"Sending messages to ChatGPT web is not supported. {WHY_NO_SEND}",
            hint="Use another provider for this prompt (see ian_providers).", provider=INFO.id)


def provider() -> ChatGPTAdapter:
    return ChatGPTAdapter()
