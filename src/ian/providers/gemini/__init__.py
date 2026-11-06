"""Gemini (gemini.google.com) over pure HTTP — the `http` rung.

Verified live 2026-11-05: chat + conversation continuation with plain HTTP and a
Google cookie jar, no browser running.
"""

from __future__ import annotations

import random
from typing import Any

from ian.domain.errors import ProtocolDrift, QuotaExhausted, UpstreamError
from ian.domain.models import (
    Artifact,
    AskRequest,
    AskResult,
    Capability,
    CapabilitySpec,
    CapabilityStatus,
    Catalog,
    Conversation,
    Credentials,
    ModelOption,
    ProviderInfo,
    Rung,
)
from ian.providers.gemini import protocol as p
from ian.providers.google.session import GoogleWebSession, stale

APP_URL = "https://gemini.google.com/app"
BASE = "https://gemini.google.com"

_V, _E, _U = CapabilityStatus.VERIFIED, CapabilityStatus.EXPERIMENTAL, CapabilityStatus.UNSUPPORTED

INFO = ProviderInfo(
    id="gemini",
    name="Gemini",
    home_url=APP_URL,
    login_url="https://accounts.google.com/ServiceLogin?continue=https://gemini.google.com/app",
    capabilities=(
        CapabilitySpec(Capability.CHAT, _V, (Rung.HTTP, Rung.MINT), "2026-11-05"),
        CapabilitySpec(Capability.CONVERSATION, _V, (Rung.HTTP, Rung.MINT), "2026-11-05"),
        CapabilitySpec(Capability.IMAGE_GENERATION, _E, (Rung.HTTP,),
                       notes="URLs returned; byte download is spike S2"),
        CapabilitySpec(Capability.FILES, _U, notes="content-push upload: planned"),
        CapabilitySpec(Capability.MODEL_SELECTION, _U,
                       notes="per-account model registry; header-based, planned"),
        CapabilitySpec(Capability.DEEP_RESEARCH, _U, notes="planned"),
        CapabilitySpec(Capability.VIDEO_GENERATION, _U, notes="planned (Veo, daily quota)"),
    ),
    notes="Google account session; same cookie set as NotebookLM.",
    auth_cookies=("__Secure-1PSID", "SAPISID"),
)

LOGIN_HINT = "Ask the user to run `ian login gemini`."


class GeminiAdapter:
    info = INFO

    def __init__(self, language: str = "es"):
        self.language = language

    async def check_session(self, creds: Credentials) -> str:
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            await s.page_tokens(APP_URL, force=True)
        return "authenticated over HTTP (app tokens present)"

    async def catalog(self, creds: Credentials) -> Catalog:
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            tokens = await s.page_tokens(APP_URL)
            params = {"rpcids": p.RPC_USER_STATUS, "source-path": "/app",
                      "bl": tokens.get("bl", ""), "f.sid": tokens.get("sid", ""),
                      "hl": self.language, "_reqid": str(random.randint(100000, 999999)),
                      "rt": "c"}
            r = await s.request("POST", BASE + p.BATCH_PATH, params=params,
                                data=p.build_batch_form(p.RPC_USER_STATUS, "[]", tokens["at"]),
                                headers={"Origin": BASE, "Referer": BASE + "/",
                                         "X-Same-Domain": "1",
                                         "Content-Type":
                                         "application/x-www-form-urlencoded;charset=utf-8"})
        body = p.parse_batch(r.text, p.RPC_USER_STATUS) if r.status_code == 200 else None
        if body is None:
            return Catalog(provider=INFO.id, via="http", notes=[
                f"model list RPC unavailable (HTTP {r.status_code}); default model only"])
        plan, models = p.parse_user_status(body)
        return Catalog(provider=INFO.id, via="http", plan=plan,
                       default_model=models[0][0] if models else None,
                       models=[ModelOption(id=i, label=lbl, notes=d) for i, lbl, d in models],
                       tools=["image_generation"],
                       notes=["plan inferred from account flags (gemini_webapi mapping)",
                              "default_model = first listed (not confirmed as default)",
                              "model selection pending (step 3)"])

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        previous = p.ThreadState.from_dict(conversation.state if conversation else None)
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            tokens = await s.page_tokens(APP_URL)
            params = {"hl": self.language, "_reqid": str(random.randint(100000, 999999)),
                      "rt": "c", "bl": tokens.get("bl", ""), "f.sid": tokens.get("sid", "")}
            r = await s.request(
                "POST", BASE + p.GENERATE_PATH, params=params,
                data=p.build_generate_form(request.prompt, tokens["at"], previous,
                                           self.language),
                headers={"Origin": BASE, "Referer": BASE + "/", "X-Same-Domain": "1",
                         "Content-Type": "application/x-www-form-urlencoded;charset=utf-8"})
            if r.status_code in (400, 401, 403):
                s.invalidate_tokens()  # stale `at`/`bl`: the next attempt re-scrapes them
                raise stale(INFO.id, INFO.name, f"HTTP {r.status_code}")
            if r.status_code != 200:
                raise UpstreamError(f"Gemini returned HTTP {r.status_code}", provider=INFO.id)

        reply = p.parse_reply(r.text, previous)
        if reply.error_code == p.ERR_SESSION_REJECTED:
            # Cached page tokens may outlive the session: drop them so the recovery policy
            # re-checks the app page (-> NeedsMint if signed out) instead of failing here.
            for k in ("at", "bl", "sid"):
                creds.tokens.pop(k, None)
            raise stale(INFO.id, INFO.name, f"service error {p.ERR_SESSION_REJECTED}")
        self._raise_for_code(reply.error_code)
        if not reply.text and not reply.image_urls:
            raise ProtocolDrift(
                f"Gemini answered ({reply.frames} frames) but no reply text was found.",
                hint="The web protocol may have changed; run `ian verify gemini` and report.",
                provider=INFO.id)
        native = reply.thread.cid
        result = AskResult(
            provider=INFO.id, text=reply.text, conversation_id=f"gemini:{native}",
            url=f"{APP_URL}/{native.removeprefix('c_')}" if native else None,
            artifacts=[Artifact(kind="image", url=u) for u in reply.image_urls])
        return result, reply.thread.to_dict()

    @staticmethod
    def _raise_for_code(code: int | None) -> None:
        if code is None:
            return
        if code == p.ERR_USAGE_LIMIT:
            raise QuotaExhausted("Gemini usage limit reached for this account/model.",
                                 hint="Wait for the quota to reset or use another provider "
                                      "(ian_consult lists alternatives).", provider=INFO.id)
        if code == p.ERR_IP_BLOCKED:
            raise UpstreamError("Google temporarily flagged this IP.",
                                hint="Slow down; retry later from the same network.",
                                provider=INFO.id)
        raise UpstreamError(f"Gemini returned service error {code}.", provider=INFO.id,
                            hint="1013 is usually transient — retry once." if code ==
                            p.ERR_TEMPORARY else "")


def provider() -> GeminiAdapter:
    return GeminiAdapter()
