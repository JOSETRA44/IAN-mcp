"""ChatGPT (chatgpt.com): HTTP for everything except the moment of sending.

Evidence (docs/research/2026-11-05-chatgpt-http.md):
- session, profile, conversation list/read and file downloads work over pure HTTP;
- the send path is gated by client-side security controls (proof-of-work over a browser
  fingerprint, Turnstile, session-observer telemetry). IAN does not forge them: the site's
  own UI sends inside an *ephemeral* off-screen browser (~6-8 s), closed as soon as the
  server has registered the message; generation continues server-side and the answer,
  including generated images, is read over HTTP.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from pathlib import Path
from typing import Any

from ian.domain.errors import NeedsUser, ProtocolDrift, UpstreamError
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
    ProviderInfo,
    Rung,
)
from ian.infrastructure import paths
from ian.providers._sdk.page import Page, classify_page, ephemeral_page
from ian.providers._sdk.web import WebSession
from ian.providers.chatgpt import protocol as p

BASE = "https://chatgpt.com"
HOST = "chatgpt.com"
COMPOSER = "#prompt-textarea, div[contenteditable='true'].ProseMirror"
FILE_INPUT = "input[type='file']"
LOGIN_HINT = "Ask the user to run `ian login chatgpt`."
_V = CapabilityStatus.VERIFIED
_SEND = (Rung.HTTP, Rung.PAGE)

INFO = ProviderInfo(
    id="chatgpt",
    name="ChatGPT",
    home_url=f"{BASE}/",
    login_url=f"{BASE}/auth/login",
    auth_cookies=("__Secure-next-auth.session-token*",),
    login_mode="plain",
    capabilities=(
        CapabilitySpec(Capability.CHAT, _V, _SEND, "2026-11-05",
                       notes="ephemeral browser per send"),
        CapabilitySpec(Capability.CONVERSATION, _V, _SEND, "2026-11-05"),
        CapabilitySpec(Capability.IMAGE_GENERATION, _V, _SEND, "2026-11-05",
                       notes="images downloaded over HTTP"),
        CapabilitySpec(Capability.FILES, _V, _SEND, "2026-11-05",
                       notes="attached through the site's UI (image input verified)"),
    ),
    notes="HTTP for session/reads/downloads; the site's own UI only for sending.",
)
HEADERS = {"Origin": BASE, "Referer": f"{BASE}/", "Accept": "application/json"}
REGISTER_TIMEOUT_S = 45
ANSWER_TIMEOUT_S = 300


class ChatGPTAdapter:
    info = INFO

    def _http(self, creds: Credentials) -> WebSession:
        return WebSession(creds, INFO.name, (HOST,), headers=HEADERS)

    async def _auth(self, s: WebSession) -> dict[str, str]:
        r = await s.request("GET", f"{BASE}/api/auth/session")
        if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
            raise UpstreamError(f"ChatGPT session endpoint returned HTTP {r.status_code}",
                                provider=INFO.id)
        token = r.json().get("accessToken")
        if not token:
            raise NeedsUser("The ChatGPT session is signed out.", hint=LOGIN_HINT,
                            provider=INFO.id)
        return {"Authorization": f"Bearer {token}"}

    async def _get_json(self, s: WebSession, path: str, auth: dict[str, str],
                        **params: Any) -> Any:
        r = await s.request("GET", BASE + path, headers=auth, params=params or None)
        if r.status_code != 200:
            raise UpstreamError(f"ChatGPT GET {path.split('?')[0]} returned {r.status_code}",
                                provider=INFO.id)
        return r.json()

    async def check_session(self, creds: Credentials) -> str:
        async with self._http(creds) as s:
            auth = await self._auth(s)
            await self._get_json(s, "/backend-api/me", auth)
        return "authenticated over HTTP (sending uses a short-lived browser)"

    async def catalog(self, creds: Credentials) -> Catalog:
        async with self._http(creds) as s:
            auth = await self._auth(s)
            default, models = p.parse_models(await self._get_json(s, "/backend-api/models",
                                                                  auth))
            gpts = p.parse_gizmos((await self._get_json(
                s, "/backend-api/gizmos/bootstrap", auth)).get("gizmos", []), "gpt")
            projects = p.parse_gizmos((await self._get_json(
                s, "/backend-api/gizmos/snorlax/sidebar", auth)).get("items", []), "project")
            accounts = (await self._get_json(s, "/backend-api/accounts/check/v4-2023-04-27",
                                             auth)).get("accounts", {})
        acct = next(iter(accounts.values()), {}) if isinstance(accounts, dict) else {}
        plan = (acct.get("account") or {}).get("plan_type")
        tools = sorted({t for m in models for t in m.tools})
        return Catalog(provider=INFO.id, via="http", plan=plan, default_model=default,
                       models=models, tools=tools, assistants=gpts, projects=projects,
                       notes=["model: verified via ?model=<id>; reasoning/tools selection "
                              "pending (step 3)"])

    async def ask(self, request: AskRequest, creds: Credentials,
                  conversation: Conversation | None) -> tuple[AskResult, dict[str, Any]]:
        conv_id = (conversation.state.get("conv") if conversation else None) or None
        files = [a.path for a in request.files]
        async with self._http(creds) as s:
            auth = await self._auth(s)
            known: set[str] = set()
            before: dict[str, Any] = {}
            hydrate_snippet = ""
            if conv_id:
                conv = await self._get_json(s, f"/backend-api/conversation/{conv_id}", auth)
                known = set(p.user_message_ids(conv))
                chain = p.path_to_leaf(conv)
                hydrate_snippet = next((p.text_of(m).strip()[:30] for m in reversed(chain)
                                        if p.text_of(m).strip()), "")
            else:
                listing = await self._get_json(s, "/backend-api/conversations", auth,
                                               offset=0, limit=5, order="updated")
                before = {it["id"]: it.get("update_time") for it in listing.get("items", [])}

            url = f"{BASE}/c/{conv_id}" if conv_id else f"{BASE}/"
            async with ephemeral_page(INFO.id, creds.account, url, HOST) as page:
                await self._wait_ready(page, hydrate_snippet)
                if files:
                    await page.attach_files(FILE_INPUT, files)
                    await asyncio.sleep(3 + 2 * len(files))  # let the site upload them
                await page.replace_text(COMPOSER, request.prompt)
                await asyncio.sleep(0.4)
                await page.press_enter()
                conv_id = await self._wait_registered(s, auth, request.prompt, conv_id,
                                                      known, before)
            # Browser closed: generation continues server-side; read the answer over HTTP.
            turn = await self._wait_answer(s, auth, conv_id, request.prompt, known)
            artifacts = await self._download_images(s, auth, conv_id, turn.image_file_ids)
        if not turn.text and not artifacts:
            raise ProtocolDrift("ChatGPT finished but no text or image was found.",
                                provider=INFO.id, hint="The conversation format may have changed.")
        result = AskResult(provider=INFO.id, text=turn.text, conversation_id=f"chatgpt:{conv_id}",
                           url=f"{BASE}/c/{conv_id}", artifacts=artifacts, rung=Rung.PAGE)
        return result, {"conv": conv_id}

    # ---- steps ---------------------------------------------------------------------

    async def _wait_ready(self, page: Page, hydrate_snippet: str) -> None:
        try:
            await page.wait_for(f"!!document.querySelector({json.dumps(COMPOSER)})", 25,
                                "the ChatGPT composer")
            if hydrate_snippet:  # an existing thread must be rendered before typing
                await page.wait_for(f"document.body.innerText.includes("
                                    f"{json.dumps(hydrate_snippet)})", 30,
                                    "the conversation to load")
            else:
                await asyncio.sleep(1.5)
        except UpstreamError:
            classify_page(await page.body_text(), INFO.id, LOGIN_HINT)
            raise

    async def _wait_registered(self, s: WebSession, auth: dict[str, str], prompt: str,
                               conv_id: str | None, known: set[str],
                               before: dict[str, Any]) -> str:
        deadline = time.monotonic() + REGISTER_TIMEOUT_S
        while time.monotonic() < deadline:
            await asyncio.sleep(1.2)
            candidates = [conv_id] if conv_id else [
                it["id"] for it in (await self._get_json(
                    s, "/backend-api/conversations", auth, offset=0, limit=5,
                    order="updated")).get("items", [])
                if before.get(it["id"]) != it.get("update_time")]
            for cid in candidates:
                conv = await self._get_json(s, f"/backend-api/conversation/{cid}", auth)
                if p.turn_after(conv, prompt, known).user_id:
                    return cid
        raise UpstreamError("ChatGPT did not register the message.", provider=INFO.id,
                            hint="Nothing was retried (a blind retry could duplicate the "
                                 "prompt). Try again; check chatgpt.com if it persists.")

    async def _wait_answer(self, s: WebSession, auth: dict[str, str], conv_id: str,
                           prompt: str, known: set[str]) -> p.Turn:
        deadline = time.monotonic() + ANSWER_TIMEOUT_S
        turn = p.Turn()
        while time.monotonic() < deadline:
            conv = await self._get_json(s, f"/backend-api/conversation/{conv_id}", auth)
            turn = p.turn_after(conv, prompt, known)
            if turn.complete:
                return turn
            await asyncio.sleep(1.5)
        raise UpstreamError(f"ChatGPT did not finish within {ANSWER_TIMEOUT_S}s "
                            f"(last status: {turn.status}).", provider=INFO.id,
                            hint=f"The answer may still appear at {BASE}/c/{conv_id}.")

    async def _download_images(self, s: WebSession, auth: dict[str, str], conv_id: str,
                               file_ids: list[str]) -> list[Artifact]:
        out: list[Artifact] = []
        target_dir = paths.artifacts_dir() / "chatgpt"
        target_dir.mkdir(parents=True, exist_ok=True)
        for fid in dict.fromkeys(file_ids):  # de-duplicate, keep order
            meta = await self._get_json(s, f"/backend-api/files/download/{fid}", auth,
                                        conversation_id=conv_id)
            link = meta.get("download_url")
            if not link:
                continue
            r = await s.request("GET", link if link.startswith("http") else BASE + link,
                                headers=auth)
            if r.status_code != 200:
                out.append(Artifact(kind="image", url=link))
                continue
            mime = r.headers.get("content-type", "image/png").split(";")[0]
            ext = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}.get(mime,
                                                                                        ".bin")
            path = Path(target_dir) / f"{conv_id[:8]}-{uuid.uuid4().hex[:8]}{ext}"
            path.write_bytes(r.content)
            out.append(Artifact(kind="image", path=path, mime=mime))
        return out


def provider() -> ChatGPTAdapter:
    return ChatGPTAdapter()
