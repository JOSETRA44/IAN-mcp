"""Shared Google web-session handling (Gemini today, NotebookLM next).

Measured facts this code is built on (docs/research/2026-11-05-session-evidence.md):
- A full .google.com cookie jar authenticates gemini.google.com over plain HTTP; the
  page tokens SNlM0e (`at`), cfb2h (`bl`) and FdrFJe (`f.sid`) are re-scraped from
  the app HTML whenever missing or rejected.
- RotateCookies over HTTP refreshes *SIDCC (and, measured, a 600 s __Secure-1PSIDRTS)
  but is reported NOT to renew *PSIDTS from a non-browser client (nlm #316) — that
  needs the `mint` rung. Whether it does with Chrome TLS impersonation is spike S1.
- Rotating too often is flagged as automation (gemini-web-to-api #82) → never more
  than once per 10 min, jittered.
- Rotation invalidates the previous cookie value, so a *borrowed* session (owned by a
  browser or another tool) is never rotated by IAN: that is what logged the user's
  Chrome out in the old gemini-web-api.
"""

from __future__ import annotations

import asyncio
import random
import re
import time
from typing import Any, Literal

from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import RequestException

from ian.domain.errors import NeedsMint, NeedsUser, SessionStale, UpstreamError
from ian.domain.models import Credentials

ROTATE_URL = "https://accounts.google.com/RotateCookies"
MIN_ROTATE_INTERVAL_S = 600
IMPERSONATE = "chrome"
_TOKEN_RES = {
    "at": re.compile(r'"SNlM0e":"([^"]+)"'),
    "bl": re.compile(r'"cfb2h":"([^"]+)"'),
    "sid": re.compile(r'"FdrFJe":"([^"]+)"'),
}
_TRACKED_DOMAIN = re.compile(r"(^|\.)google\.com$|(^|\.)googleusercontent\.com$")


class GoogleWebSession:
    def __init__(self, creds: Credentials, provider_name: str, login_hint: str):
        self.creds = creds
        self.provider_name = provider_name
        self.login_hint = login_hint
        self.http = AsyncSession(impersonate=IMPERSONATE, timeout=(15, 120))  # (connect, read)
        for c in creds.cookies:
            if _TRACKED_DOMAIN.search((c.get("domain") or "").lstrip(".")):
                self.http.cookies.set(c["name"], c["value"], domain=c.get("domain", ""),
                                      path=c.get("path") or "/")

    async def __aenter__(self) -> GoogleWebSession:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.sync_back()
        await self.http.close()

    async def request(self, method: Literal["GET", "POST"], url: str, **kw: Any) -> Any:
        """HTTP with one retry on transient network failures (DNS, connect, reset).

        Network trouble is not an auth problem: it must surface as a typed, retryable
        UpstreamError — never as a raw curl traceback, never as SessionStale (which
        would make the recovery policy relaunch a browser for nothing)."""
        for attempt in (1, 2):
            try:
                return await self.http.request(method, url, **kw)
            except RequestException as exc:
                if attempt == 2:
                    raise UpstreamError(
                        f"Network error talking to {self.provider_name}: "
                        f"{type(exc).__name__}", provider=self.creds.provider,
                        hint="Check the internet connection/DNS and retry.") from None
                await asyncio.sleep(2)
        raise AssertionError("unreachable")

    # ---- tokens --------------------------------------------------------------------

    async def page_tokens(self, app_url: str, *, force: bool = False) -> dict[str, str]:
        t = self.creds.tokens
        if not force and t.get("at") and t.get("bl"):
            return t
        await self.maybe_rotate()
        r = await self.request("GET", app_url, allow_redirects=True)
        if "accounts.google.com" in str(r.url) or r.status_code in (401, 403):
            raise self._dead_session("login wall when loading the app")
        if r.status_code != 200:
            raise UpstreamError(f"{self.provider_name} app page returned HTTP {r.status_code}",
                                provider=self.creds.provider)
        found = {k: m.group(1) for k, rx in _TOKEN_RES.items() if (m := rx.search(r.text))}
        if "at" not in found:
            # Signed-out pages can still be HTTP 200 (nlm #380): no SNlM0e = no session.
            raise self._dead_session("app page has no session token (signed-out page)")
        t.update(found)
        return t

    async def maybe_rotate(self) -> bool:
        """Best-effort RotateCookies, rate-limited and jittered; never on borrowed sessions."""
        if self.creds.owner != "ian":
            return False
        last = float(self.creds.tokens.get("rotated_at", "0"))
        if time.time() - last < MIN_ROTATE_INTERVAL_S + random.uniform(0, 120):
            return False
        try:
            r = await self.http.post(ROTATE_URL, data='[000,"-0000000000000000000"]',
                                     headers={"Content-Type": "application/json",
                                              "Origin": "https://accounts.google.com"})
            ok = r.status_code == 200
        except Exception:
            ok = False
        self.creds.tokens["rotated_at"] = str(time.time())
        return ok

    def invalidate_tokens(self) -> None:
        for k in ("at", "bl", "sid"):
            self.creds.tokens.pop(k, None)

    # ---- cookies back into the vault model ----------------------------------------

    def sync_back(self) -> None:
        """Copy the jar (incl. rotated values) back into creds so the vault persists it."""
        merged: dict[tuple[str, str, str], dict[str, Any]] = {
            (c["name"], c.get("domain", ""), c.get("path") or "/"): c for c in self.creds.cookies}
        for ck in self.http.cookies.jar:
            key = (ck.name, ck.domain or "", ck.path or "/")
            prev = merged.get(key, {})
            merged[key] = {**prev, "name": ck.name, "value": ck.value or "",
                           "domain": ck.domain or "", "path": ck.path or "/",
                           "expires": ck.expires if ck.expires is not None else -1,
                           "secure": bool(ck.secure)}
        self.creds.cookies = list(merged.values())

    def _dead_session(self, why: str) -> Exception:
        if self.creds.owner != "ian":
            return NeedsUser(
                f"{self.provider_name} session ({self.creds.minted_by}) is no longer valid: {why}.",
                hint=f"This session is borrowed, so IAN does not refresh it. {self.login_hint}",
                provider=self.creds.provider)
        return NeedsMint(
            f"{self.provider_name} session expired over HTTP: {why}.",
            hint=f"IAN will try a short headless refresh; if that fails: {self.login_hint}",
            provider=self.creds.provider)


def stale(provider: str, name: str, why: str) -> SessionStale:
    return SessionStale(f"{name} rejected the request: {why}.",
                        hint="Retrying after refreshing page tokens.", provider=provider)
