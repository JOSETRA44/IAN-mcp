"""Claude.ai (claude.ai web app) over HTTP — the `http` rung.

Session = the `sessionKey` cookie from a human sign-in in IAN's dedicated profile
(`ian login claude`). Claude.ai sessions cannot be renewed over HTTP; when one is
rejected the user must sign in again. Browser challenges are reported, never solved.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any, TypeVar

from ian.domain.errors import Challenge, NeedsUser, ProtocolDrift, QuotaExhausted, UpstreamError
from ian.domain.models import (
    AskRequest,
    AskResult,
    Capability,
    CapabilitySpec,
    CapabilityStatus,
    Catalog,
    Conversation,
    Credentials,
    NamedItem,
    ProviderInfo,
    Rung,
)
from ian.providers._sdk.transport import PageTransport, Transport, with_page_fallback
from ian.providers._sdk.web import WebSession
from ian.providers.claude import protocol as p

T = TypeVar("T")
_V, _U = CapabilityStatus.VERIFIED, CapabilityStatus.UNSUPPORTED

INFO = ProviderInfo(
    id="claude",
    name="Claude.ai",
    home_url=f"{p.BASE}/new",
    login_url=f"{p.BASE}/login",
    auth_cookies=("sessionKey",),
    login_mode="plain",
    capabilities=(
        CapabilitySpec(Capability.CHAT, _V, (Rung.HTTP, Rung.PAGE), "2026-11-05"),
        CapabilitySpec(Capability.CONVERSATION, _V, (Rung.HTTP, Rung.PAGE), "2026-11-05"),
        CapabilitySpec(Capability.FILES, _U, notes="upload endpoint: planned"),
        CapabilitySpec(Capability.MODEL_SELECTION, _U, notes="account default model"),
    ),
    notes="claude.ai web session (sessionKey); not the Anthropic API.",
)
LOGIN_HINT = "Ask the user to run `ian login claude`."
HEADERS = {"Origin": p.BASE, "Referer": f"{p.BASE}/new", "Accept": "application/json"}


class ClaudeWebAdapter:
    info = INFO

    def __init__(self, timezone: str | None = None):
        self.timezone = timezone or os.environ.get("IAN_TIMEZONE", "UTC")

    def _session(self, creds: Credentials) -> WebSession:
        return WebSession(creds, INFO.name, ("claude.ai",), read_timeout=300, headers=HEADERS)

    async def _org(self, t: Transport, *, force: bool = False) -> str:
        if not force and t.creds.tokens.get("org"):
            return t.creds.tokens["org"]
        r = await t.request("GET", f"{p.BASE}/api/organizations")
        self._raise_for_response(r)
        org = p.pick_org(r.json())
        if not org:
            raise ProtocolDrift("No Claude.ai organization with chat capability found.",
                                provider=INFO.id, hint="Check the account at claude.ai.")
        t.creds.tokens["org"] = org
        return org

    async def _run(self, creds: Credentials, step: Callable[[Transport], Awaitable[T]]) -> T:
        """HTTP first; from inside the real claude.ai page if Cloudflare challenges."""
        return await with_page_fallback(INFO, creds, self._session, step, host="claude.ai")

    async def check_session(self, creds: Credentials) -> str:
        used: list[str] = []

        async def step(t: Transport) -> None:
            await self._org(t, force=True)
            used.append("page" if isinstance(t, PageTransport) else "HTTP")

        await self._run(creds, step)
        return f"authenticated over {used[-1]} (organization resolved)"

    async def catalog(self, creds: Credentials) -> Catalog:
        async def step(t: Transport) -> Catalog:
            org = await self._org(t)
            r = await t.request("GET", f"{p.BASE}/api/bootstrap")
            self._raise_for_response(r)
            plan, models, tools = p.parse_bootstrap(r.json())
            projects: list[NamedItem] = []
            r = await t.request("GET", f"{p.BASE}/api/organizations/{org}/projects",
                                params={"limit": 50})
            if r.status_code == 200:
                projects = [NamedItem(x.get("uuid", ""), x.get("name", ""), "project")
                            for x in r.json() if isinstance(x, dict)]
            styles: list[NamedItem] = []
            r = await t.request("GET", f"{p.BASE}/api/organizations/{org}/list_styles")
            if r.status_code == 200:
                data = r.json()
                for group in ("defaultStyles", "customStyles"):
                    styles += [NamedItem(x.get("key") or x.get("uuid") or "",
                                         x.get("name", ""), "style")
                               for x in data.get(group) or [] if isinstance(x, dict)]
            via = "page" if isinstance(t, PageTransport) else "http"
            return Catalog(provider=INFO.id, via=via, plan=plan,
                           default_model=models[0].id if models else None, models=models,
                           tools=tools, assistants=styles, projects=projects,
                           notes=["default_model = first listed (not confirmed as default)",
                                  "model/reasoning selection pending (step 3)"])

        return await self._run(creds, step)

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        initial = dict(conversation.state) if conversation else {}

        async def step(t: Transport) -> tuple[AskResult, dict[str, Any]]:
            state = dict(initial)
            org = await self._org(t)
            conv_api = f"{p.BASE}/api/organizations/{org}/chat_conversations"
            if not state.get("conv"):
                conv = str(uuid.uuid4())
                r = await t.request("POST", conv_api, json={
                    "uuid": conv, "name": f"IAN {datetime.now(UTC):%Y-%m-%d %H:%M}"})
                self._raise_for_response(r)
                state = {"conv": conv, "parent": p.ROOT_PARENT}
            r = await t.request(
                "POST", f"{conv_api}/{state['conv']}/completion",
                json=p.completion_body(request.prompt, state["parent"], self.timezone),
                headers={"Accept": "text/event-stream",
                         "Referer": f"{p.BASE}/chat/{state['conv']}"})
            self._raise_for_response(r)
            reply = p.parse_sse(r.text)
            if reply.error_type:
                self._raise_typed(reply.error_type, reply.error_message, {})
            if not reply.text:
                raise ProtocolDrift("Claude.ai answered but no completion text was found.",
                                    provider=INFO.id, hint="The web protocol may have changed.")
            # The next turn must hang off the message just produced.
            r = await t.request("GET", f"{conv_api}/{state['conv']}",
                                params={"tree": "True", "rendering_mode": "messages"})
            if r.status_code == 200:
                state["parent"] = r.json().get("current_leaf_message_uuid") or state["parent"]
            rung = Rung.PAGE if isinstance(t, PageTransport) else Rung.HTTP
            return AskResult(provider=INFO.id, text=reply.text,
                             conversation_id=f"claude:{state['conv']}",
                             url=f"{p.BASE}/chat/{state['conv']}", rung=rung), state

        return await self._run(creds, step)

    # ---- error mapping -------------------------------------------------------------

    def _raise_for_response(self, r: Any) -> None:
        if r.status_code < 400:
            return
        ctype = r.headers.get("content-type", "")
        if r.headers.get("cf-mitigated") == "challenge" or "text/html" in ctype:
            raise Challenge(
                f"Claude.ai returned a browser challenge (HTTP {r.status_code}).",
                hint="IAN does not solve challenges. Open claude.ai in a normal browser and "
                     "retry later; if it persists, run `ian login claude` again.",
                provider=INFO.id)
        etype, message, details = p.error_from_json(r.text)
        self._raise_typed(etype or f"http_{r.status_code}", message, details, r.status_code)

    @staticmethod
    def _raise_typed(etype: str, message: str, details: dict[str, Any],
                     status: int | None = None) -> None:
        if etype == "rate_limit_error" or status == 429:
            reset = details.get("resetsAt")
            when = (datetime.fromtimestamp(reset, UTC).isoformat(timespec="minutes")
                    if isinstance(reset, int | float) else "")
            raise QuotaExhausted("Claude.ai usage limit reached for this account.",
                                 reset_hint=when, provider=INFO.id,
                                 hint=f"Resets at {when} UTC." if when else
                                 "Wait for the limit to reset or use another provider.")
        if etype in ("permission_error", "authentication_error") or status in (401, 403):
            raise NeedsUser("Claude.ai rejected the session.", hint=LOGIN_HINT, provider=INFO.id)
        raise UpstreamError(f"Claude.ai error {etype}: {message[:200]}", provider=INFO.id)


def provider() -> ClaudeWebAdapter:
    return ClaudeWebAdapter()
