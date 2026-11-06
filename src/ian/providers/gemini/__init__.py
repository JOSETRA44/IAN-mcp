"""Gemini (gemini.google.com) over pure HTTP — the `http` rung.

Verified live 2026-11-05: chat + conversation continuation with plain HTTP and a
Google cookie jar, no browser running.
"""

from __future__ import annotations

import mimetypes
import random
import uuid
from typing import Any

from ian.domain.errors import (
    CapabilityUnsupported,
    ProtocolDrift,
    QuotaExhausted,
    UpstreamError,
)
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
    RemoteConversation,
    Rung,
    TranscriptMessage,
)
from ian.infrastructure import paths
from ian.providers.gemini import protocol as p
from ian.providers.google.session import GoogleWebSession, stale

APP_URL = "https://gemini.google.com/app"
BASE = "https://gemini.google.com"
UPLOAD_URL = "https://content-push.googleapis.com/upload"
UPLOAD_HEADERS = {"Origin": BASE, "Referer": BASE + "/", "X-Tenant-Id": "bard-storage",
                  "Push-ID": "feeds/mcudyrk2a4khkz"}

_V, _E, _U = CapabilityStatus.VERIFIED, CapabilityStatus.EXPERIMENTAL, CapabilityStatus.UNSUPPORTED

INFO = ProviderInfo(
    id="gemini",
    name="Gemini",
    home_url=APP_URL,
    login_url="https://accounts.google.com/ServiceLogin?continue=https://gemini.google.com/app",
    capabilities=(
        CapabilitySpec(Capability.CHAT, _V, (Rung.HTTP, Rung.MINT), "2026-11-05"),
        CapabilitySpec(Capability.CONVERSATION, _V, (Rung.HTTP, Rung.MINT), "2026-11-05"),
        CapabilitySpec(Capability.IMAGE_GENERATION, _V, (Rung.HTTP,), "2026-11-05",
                       notes="generated images downloaded over HTTP"),
        CapabilitySpec(Capability.FILES, _V, (Rung.HTTP,), "2026-11-05",
                       notes="content-push upload (text + image verified)"),
        CapabilitySpec(Capability.MODEL_SELECTION, _V, (Rung.HTTP, Rung.MINT), "2026-11-05",
                       notes="per-account model header; confirmed by the response"),
        CapabilitySpec(Capability.DEEP_RESEARCH, _U,
                       notes="multi-step task RPCs not wired; not verifiable yet"),
        CapabilitySpec(Capability.VIDEO_GENERATION, _U, notes="planned (Veo, daily quota)"),
    ),
    notes="Google account session; same cookie set as NotebookLM.",
    auth_cookies=("__Secure-1PSID", "SAPISID"),
)

LOGIN_HINT = "Ask the user to run `ian login gemini`."


class GeminiAdapter:
    info = INFO
    ACCEPTS = frozenset({"model"})

    async def _upload(self, s: GoogleWebSession, request: AskRequest) -> list[Any] | None:
        """content-push upload (knowledge from gemini_webapi); returns message[3] refs."""
        if not request.files:
            return None
        refs: list[Any] = []
        for a in request.files:
            mime = a.mime or mimetypes.guess_type(a.path.name)[0] or "application/octet-stream"
            r = await s.request("POST", UPLOAD_URL, headers=UPLOAD_HEADERS,
                                multipart={"file": (a.path.name, mime, a.path.read_bytes())},
                                allow_redirects=True)
            if r.status_code != 200 or not r.text.strip():
                raise UpstreamError(f"Gemini file upload failed (HTTP {r.status_code}).",
                                    provider=INFO.id)
            refs.append([[r.text.strip()], a.path.name])
        return refs

    async def _download_images(self, s: GoogleWebSession, urls: list[str],
                               cid: str) -> list[Artifact]:
        """Generated images over HTTP with the session; full-size suffix when absent.
        A URL that will not download is returned as-is (still viewable in a browser)."""
        out: list[Artifact] = []
        target = paths.artifacts_dir() / "gemini"
        target.mkdir(parents=True, exist_ok=True)
        for url in urls:
            full = url if "=s" in url.rsplit("/", 1)[-1] else url + "=s2048-rj"
            try:
                r = await s.request("GET", full, allow_redirects=True,
                                    headers={"Referer": BASE + "/"})
            except UpstreamError:
                r = None
            ctype = (r.headers.get("content-type", "") if r is not None else "").split(";")[0]
            if r is None or r.status_code != 200 or not ctype.startswith("image/"):
                out.append(Artifact(kind="image", url=url))
                continue
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(ctype,
                                                                                       ".img")
            path = target / f"{cid.removeprefix('c_')[:8]}-{uuid.uuid4().hex[:8]}{ext}"
            path.write_bytes(r.content)
            out.append(Artifact(kind="image", path=path, mime=ctype))
        return out

    def __init__(self, language: str = "es"):
        self.language = language

    async def check_session(self, creds: Credentials) -> str:
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            await s.page_tokens(APP_URL, force=True)
        return "authenticated over HTTP (app tokens present)"

    async def _rpc(self, s: GoogleWebSession, rpcid: str, payload: str = "[]") -> Any:
        tokens = await s.page_tokens(APP_URL)
        params = {"rpcids": rpcid, "source-path": "/app", "bl": tokens.get("bl", ""),
                  "f.sid": tokens.get("sid", ""), "hl": self.language,
                  "_reqid": str(random.randint(100000, 999999)), "rt": "c"}
        r = await s.request("POST", BASE + p.BATCH_PATH, params=params,
                            data=p.build_batch_form(rpcid, payload, tokens["at"]),
                            headers={"Origin": BASE, "Referer": BASE + "/", "X-Same-Domain": "1",
                                     "Content-Type":
                                     "application/x-www-form-urlencoded;charset=utf-8"})
        return p.parse_batch(r.text, rpcid) if r.status_code == 200 else None

    # ---- history (read-only) ---------------------------------------------------------

    async def list_history(self, creds: Credentials, limit: int) -> list[RemoteConversation]:
        found: dict[str, RemoteConversation] = {}
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            for pinned in (True, False):
                body = await self._rpc(s, p.RPC_LIST_CHATS, p.list_chats_payload(limit, pinned))
                for cid, title, ts in p.parse_chat_list(body):
                    found.setdefault(cid, RemoteConversation(INFO.id, cid, title, ts))
        return list(found.values())

    async def read_history(self, creds: Credentials,
                           native_id: str) -> list[TranscriptMessage]:
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            body = await self._rpc(s, p.RPC_CHAT_TURNS, p.chat_turns_payload(native_id))
        return [TranscriptMessage(role, text) for role, text in p.parse_chat_turns(body)]

    async def catalog(self, creds: Credentials) -> Catalog:
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            body = await self._rpc(s, p.RPC_USER_STATUS)
        if body is None:
            return Catalog(provider=INFO.id, via="http", notes=[
                "model list RPC unavailable; default model only"])
        plan, models = p.parse_user_status(body)
        return Catalog(provider=INFO.id, via="http", plan=plan,
                       default_model=models[0].id if models else None,
                       models=[ModelOption(id=m.id, label=m.label, notes=m.description)
                               for m in models],
                       tools=["image_generation"],
                       notes=["plan inferred from account flags (gemini_webapi mapping)",
                              "default_model = first listed (not confirmed as default)",
                              "model selection pending (step 3)"])

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        previous = p.ThreadState.from_dict(conversation.state if conversation else None)
        async with GoogleWebSession(creds, INFO.name, LOGIN_HINT) as s:
            extra_headers: dict[str, str] = {}
            labels: list[str] = []
            model_number: int | None = None
            if request.model:
                status = await self._rpc(s, p.RPC_USER_STATUS)
                _, models = p.parse_user_status(status)
                chosen = next((m for m in models if request.model in (m.id, m.label)), None)
                if chosen is None:
                    raise CapabilityUnsupported(
                        f"Gemini model {request.model!r} is not available on this account.",
                        hint="Valid: " + ", ".join(f"{m.id} ({m.label})" for m in models),
                        provider=INFO.id)
                labels = [m.label for m in models]
                capacity, field = p.account_capacity(status)
                extra_headers = p.model_headers(chosen.id, chosen.number, capacity, field)
                model_number = chosen.number
            tokens = await s.page_tokens(APP_URL)
            params = {"hl": self.language, "_reqid": str(random.randint(100000, 999999)),
                      "rt": "c", "bl": tokens.get("bl", ""), "f.sid": tokens.get("sid", "")}
            r = await s.request(
                "POST", BASE + p.GENERATE_PATH, params=params,
                data=p.build_generate_form(request.prompt, tokens["at"], previous,
                                           self.language, await self._upload(s, request),
                                           model_number),
                headers={"Origin": BASE, "Referer": BASE + "/", "X-Same-Domain": "1",
                         "Content-Type": "application/x-www-form-urlencoded;charset=utf-8",
                         **extra_headers})
            if r.status_code in (400, 401, 403):
                s.invalidate_tokens()  # stale `at`/`bl`: the next attempt re-scrapes them
                raise stale(INFO.id, INFO.name, f"HTTP {r.status_code}")
            if r.status_code != 200:
                raise UpstreamError(f"Gemini returned HTTP {r.status_code}", provider=INFO.id)
            early = p.parse_reply(r.text, previous)
            images = await self._download_images(s, early.image_urls, early.thread.cid) \
                if early.image_urls else []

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
            artifacts=images)
        if labels:
            # Verified 2026-11-05: the response names the model that answered.
            used = [lbl for lbl in labels if lbl in r.text]
            result.applied["model"] = used[0] if len(used) == 1 else used
            result.model = used[0] if len(used) == 1 else None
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
