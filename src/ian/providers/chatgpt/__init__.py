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
from datetime import datetime
from pathlib import Path
from typing import Any

from ian.domain.errors import (
    CapabilityUnsupported,
    NeedsUser,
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
    ProviderInfo,
    RemoteConversation,
    Rung,
    TranscriptMessage,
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
        CapabilitySpec(Capability.MODEL_SELECTION, _V, _SEND, "2026-11-05",
                       notes="?model=<slug>; reasoning via the catalog's model variants"),
        CapabilitySpec(Capability.WEB_SEARCH, _V, _SEND, "2026-11-05",
                       notes="composer tools menu; confirmed by web.run in the record"),
        CapabilitySpec(Capability.DEEP_RESEARCH, CapabilityStatus.EXPERIMENTAL, _SEND,
                       notes="starts the Deep Research App (verified); its report stays in "
                             "ChatGPT's panel, not returned as text"),
        CapabilitySpec(Capability.FILES, _V, _SEND, "2026-11-05",
                       notes="attached through the site's UI (image input verified)"),
    ),
    notes="HTTP for session/reads/downloads; the site's own UI only for sending.",
)
HEADERS = {"Origin": BASE, "Referer": f"{BASE}/", "Accept": "application/json"}
REGISTER_TIMEOUT_S = 45
ANSWER_TIMEOUT_S = 300
# Polling politely: measured 2026-11-06, ~1 GET/s while waiting led to HTTP 429 on
# /backend-api/conversation* after a few image runs in a row.
REGISTER_POLL_S = 2.0
ANSWER_POLL_S = ((30, 2.0), (90, 4.0), (None, 8.0))  # (until elapsed s, interval)
MAX_BACKOFF_S = 30.0
RATE_LIMIT_GIVE_UP_S = 60.0  # rate-limited this long without a break: stop, report it


def _rate_limited(r: Any) -> QuotaExhausted:
    retry = r.headers.get("retry-after") or ""
    return QuotaExhausted("ChatGPT is rate-limiting this account (HTTP 429).",
                          reset_hint=f"retry after {retry}s" if retry.isdigit() else "",
                          hint="Wait a few minutes before sending more; IAN already backed "
                               "off. Use another provider meanwhile.", provider=INFO.id)


def _backoff(exc: QuotaExhausted, attempt: int) -> float:
    hinted = exc.reset_hint.removeprefix("retry after ").removesuffix("s")
    base = float(hinted) if hinted.isdigit() else 2.0 * 2 ** attempt
    return min(MAX_BACKOFF_S, base)
DEEP_RESEARCH_TIMEOUT_S = 45 * 60


TOOL_LABELS = p.TOOL_LABELS
PLUS_BUTTON = ("Agregar archivos y más", "Add files and more", "Add photos and files")


class ChatGPTAdapter:
    info = INFO
    ACCEPTS = frozenset({"model", "tools", "assistant", "project"})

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
        if r.status_code == 429:
            raise _rate_limited(r)
        if r.status_code != 200:
            raise UpstreamError(f"ChatGPT GET {path.split('?')[0]} returned {r.status_code}",
                                provider=INFO.id)
        return r.json()

    async def check_session(self, creds: Credentials) -> str:
        async with self._http(creds) as s:
            auth = await self._auth(s)
            await self._get_json(s, "/backend-api/me", auth)
        return "authenticated over HTTP (sending uses a short-lived browser)"

    # ---- history (read-only) ---------------------------------------------------------

    async def list_history(self, creds: Credentials, limit: int) -> list[RemoteConversation]:
        async with self._http(creds) as s:
            auth = await self._auth(s)
            data = await self._get_json(s, "/backend-api/conversations", auth, offset=0,
                                        limit=min(limit, 100), order="updated")
        return [RemoteConversation(INFO.id, it["id"], it.get("title") or "(untitled)",
                                   _iso_ts(it.get("update_time")))
                for it in data.get("items", []) if it.get("id")]

    async def read_history(self, creds: Credentials,
                           native_id: str) -> list[TranscriptMessage]:
        async with self._http(creds) as s:
            auth = await self._auth(s)
            conv = await self._get_json(s, f"/backend-api/conversation/{native_id}", auth)
        out = []
        for m in p.path_to_leaf(conv):
            role = str((m.get("author") or {}).get("role") or "")
            if role == "user":
                text = p.normalize_prompt(p.text_of(m))
            elif p.is_final_reply(m):
                text = p.clean_text(p.text_of(m))
            else:
                continue  # tool calls, reasoning recaps, memory writes: not conversation
            if text.strip():
                out.append(TranscriptMessage(role, text, m.get("create_time")))
        return out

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
                       notes=["model: verified via ?model=<id>; reasoning: pick a model "
                              "variant (-thinking/-instant)"])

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
                # The page renders markdown (bold has no asterisks), so wait for plain words
                # of the last USER message, which is what was typed (bug found 2026-11-06).
                hydrate_snippet = next(
                    (p.plain_snippet(p.normalize_prompt(p.text_of(m)))
                     for m in reversed(chain)
                     if (m.get("author") or {}).get("role") == "user" and p.text_of(m).strip()),
                    "")
            else:
                listing = await self._get_json(s, "/backend-api/conversations", auth,
                                               offset=0, limit=5, order="updated")
                before = {it["id"]: it.get("update_time") for it in listing.get("items", [])}

            url = self._start_url(request, conv_id)
            async with ephemeral_page(INFO.id, creds.account, url, HOST) as page:
                await self._wait_ready(page, hydrate_snippet)
                # Clear unsent drafts FIRST: a selected tool becomes a chip inside the
                # composer text, and clearing afterwards deleted it (observed 2026-11-05).
                await page.replace_text(COMPOSER, "")
                for tool in self._menu_tools(request, conv_id):
                    await self._select_tool(page, tool)
                    if not conv_id:
                        await self._ensure_still_new(page, tool)
                if files:
                    await page.attach_files(FILE_INPUT, files)
                    await asyncio.sleep(3 + 2 * len(files))  # let the site upload them
                if self._menu_tools(request, conv_id):  # cursor sits after the tool chips
                    await page.cdp("Input.insertText", {"text": request.prompt})
                else:
                    await page.replace_text(COMPOSER, request.prompt)
                await asyncio.sleep(0.4)
                await page.press_enter()
                conv_id = await self._wait_registered(s, auth, request.prompt, conv_id,
                                                      known, before, page)
            # Browser closed: generation continues server-side; read the answer over HTTP.
            timeout = DEEP_RESEARCH_TIMEOUT_S if "deep_research" in request.tools \
                else ANSWER_TIMEOUT_S
            turn = await self._wait_answer(s, auth, conv_id, request.prompt, known, timeout)
            conv_json = await self._get_json(s, f"/backend-api/conversation/{conv_id}", auth)
            artifacts = await self._download_images(s, auth, conv_id, turn.image_file_ids)
        if not turn.text and not artifacts:
            raise ProtocolDrift("ChatGPT finished but no text or image was found.",
                                provider=INFO.id, hint="The conversation format may have changed.")
        result = AskResult(provider=INFO.id, text=turn.text, conversation_id=f"chatgpt:{conv_id}",
                           url=f"{BASE}/c/{conv_id}", artifacts=artifacts, rung=Rung.PAGE,
                           model=turn.model_slug,
                           applied=self._applied(request, turn, conv_json, artifacts))
        return result, {"conv": conv_id}

    # ---- options -------------------------------------------------------------------

    @staticmethod
    def _start_url(request: AskRequest, conv_id: str | None) -> str:
        """Verified: the client reads ?model=<slug>. GPTs live at /g/<gizmo_id>, projects
        at /g/<project_id>/project; existing threads at /c/<id>."""
        if conv_id:
            path = f"/c/{conv_id}"
        elif request.project:
            path = f"/g/{request.project}/project"
        elif request.assistant:
            path = f"/g/{request.assistant}"
        else:
            path = "/"
        return f"{BASE}{path}" + (f"?model={request.model}" if request.model else "")

    @staticmethod
    def _menu_tools(request: AskRequest, conv_id: str | None) -> list[str]:
        """Tools to pick from the composer menu. Observed 2026-11-07 (no message sent):
        choosing "Crea una imagen" on a new chat NAVIGATES to an existing image
        conversation, so every "new" image prompt landed in one old thread. In a new chat
        the image request goes as plain text instead; ChatGPT calls its image tool itself
        and `applied.images` reports whether it did."""
        tools = list(request.tools)
        if not conv_id and "image_generation" in tools:
            tools.remove("image_generation")
        return tools

    async def _ensure_still_new(self, page: Page, tool: str) -> None:
        """Never let a new request land in an existing thread (it would inherit that
        thread's history). Checked after each menu action, before anything is typed."""
        path = await page.eval("location.pathname") or ""
        if "/c/" in path:
            raise UpstreamError(
                f"Selecting {tool} moved ChatGPT into an existing conversation "
                f"({path}); nothing was sent.",
                hint="IAN refuses to mix a new request into an old thread. Retry without "
                     "that tool, or continue that thread explicitly with conversation_id.",
                provider=INFO.id)

    async def _select_tool(self, page: Page, tool: str) -> None:
        labels = TOOL_LABELS.get(tool)
        if not labels:
            raise CapabilityUnsupported(f"ChatGPT tool {tool!r} is not wired in IAN.",
                                        hint=f"Supported: {', '.join(TOOL_LABELS)}.",
                                        provider=INFO.id)
        plus = await page.center_of(
            "[...document.querySelectorAll('button')].find(b=>" + json.dumps(list(PLUS_BUTTON))
            + ".includes(b.getAttribute('aria-label')))")
        if not plus:
            raise UpstreamError("ChatGPT tools menu button not found.", provider=INFO.id)
        await page.click_at(plus)
        await asyncio.sleep(1.2)
        item = await page.center_of(
            "[...document.querySelectorAll('div,button,a,span')].filter(e=>e.offsetParent)"
            ".find(e=>" + json.dumps(list(labels))
            + ".some(l=>(e.innerText||'').trim().startsWith(l)) && e.children.length<6)")
        if not item:
            raise UpstreamError(f"ChatGPT menu entry for {tool} not found "
                                "(account may lack it, or the UI changed).", provider=INFO.id)
        await page.click_at(item)
        await asyncio.sleep(1.0)

    @staticmethod
    def _applied(request: AskRequest, turn: p.Turn, conv_json: dict[str, Any],
                 artifacts: list[Artifact]) -> dict[str, object]:
        """Only what ChatGPT's own conversation record shows."""
        applied: dict[str, object] = {}
        if turn.model_slug:
            applied["model"] = turn.model_slug
        if "web_search" in request.tools:
            applied["web_search"] = turn.searched
        if "deep_research" in request.tools:
            started = turn.model_slug == "research" or any(
                "deep_research" in n.replace(" ", "_").lower() for n in turn.tool_names)
            applied["deep_research"] = started
            if started:
                # Measured 2026-11-05: the Deep Research App delivers its report in its own
                # panel (widget), not in the conversation record IAN reads over HTTP.
                applied["report_location"] = "ChatGPT Deep Research panel (open url)"
                applied["report_in_text"] = False
        if "image_generation" in request.tools:
            applied["images"] = len(artifacts)
        gizmo = conv_json.get("gizmo_id")
        if request.assistant or request.project:
            applied["gizmo_id"] = gizmo
        if turn.tool_names:
            applied["tool_calls"] = turn.tool_names
        return applied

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
                               before: dict[str, Any], page: Page) -> str:
        """A send counts only when ChatGPT's own record contains our prompt. Candidates:
        the known thread, the page URL once it holds a real id (GPT/project chats are not
        in the general list), and recently updated items of the general list."""
        deadline = time.monotonic() + REGISTER_TIMEOUT_S
        limited: QuotaExhausted | None = None
        attempt = 0
        while time.monotonic() < deadline:
            await asyncio.sleep(REGISTER_POLL_S)
            candidates: list[str] = [conv_id] if conv_id else []
            path = await page.eval("location.pathname") or ""
            if "/c/" in path:
                from_url = path.rsplit("/c/", 1)[1].split("/")[0]
                if p.looks_like_conversation_id(from_url) and from_url not in candidates:
                    candidates.append(from_url)
            try:
                if not conv_id and len(candidates) == 0:  # list only without a URL id
                    candidates += [
                        it["id"] for it in (await self._get_json(
                            s, "/backend-api/conversations", auth, offset=0, limit=5,
                            order="updated")).get("items", [])
                        if before.get(it["id"]) != it.get("update_time")
                        and it["id"] not in candidates]
                for cid in candidates:
                    conv = await self._get_json(s, f"/backend-api/conversation/{cid}", auth)
                    if p.turn_after(conv, prompt, known).user_id:
                        return cid
                limited, attempt = None, 0
            except QuotaExhausted as exc:
                limited = exc
                await asyncio.sleep(_backoff(exc, attempt))
                attempt += 1
            except UpstreamError:
                continue  # e.g. 404 while the new thread is being created
        if limited is not None:
            raise limited
        raise UpstreamError("ChatGPT did not register the message.", provider=INFO.id,
                            hint="Nothing was retried (a blind retry could duplicate the "
                                 "prompt). Try again; check chatgpt.com if it persists.")

    async def _wait_answer(self, s: WebSession, auth: dict[str, str], conv_id: str,
                           prompt: str, known: set[str],
                           timeout: float = ANSWER_TIMEOUT_S) -> p.Turn:
        start = time.monotonic()
        deadline = start + timeout
        turn = p.Turn()
        limited: QuotaExhausted | None = None
        limited_since: float | None = None
        attempt = 0
        while time.monotonic() < deadline:
            try:
                conv = await self._get_json(s, f"/backend-api/conversation/{conv_id}", auth)
                limited, attempt, limited_since = None, 0, None
            except QuotaExhausted as exc:
                limited = exc
                limited_since = limited_since or time.monotonic()
                if time.monotonic() - limited_since > RATE_LIMIT_GIVE_UP_S:
                    exc.hint = (f"Still rate-limited after {RATE_LIMIT_GIVE_UP_S:.0f}s. The "
                                f"answer may appear at {BASE}/c/{conv_id}; wait before "
                                "sending more.")
                    raise exc from None
                await asyncio.sleep(_backoff(exc, attempt))
                attempt += 1
                continue
            turn = p.turn_after(conv, prompt, known)
            if turn.complete:
                return turn
            elapsed = time.monotonic() - start
            await asyncio.sleep(next(i for limit, i in ANSWER_POLL_S
                                     if limit is None or elapsed < limit))
        if limited is not None:
            raise limited
        raise UpstreamError(f"ChatGPT did not finish within {timeout:.0f}s "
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


def _iso_ts(value: object) -> float:
    """Provider timestamps (ISO strings or epoch numbers) -> epoch seconds."""
    if isinstance(value, int | float):
        return float(value)
    if isinstance(value, str) and value:
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0
    return 0.0


def provider() -> ChatGPTAdapter:
    return ChatGPTAdapter()
