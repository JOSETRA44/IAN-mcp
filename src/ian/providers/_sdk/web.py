"""Provider SDK: an HTTP session bound to one account's credentials.

Every web-AI adapter needs the same plumbing; keeping it here means a new provider only
writes its protocol:
- cookies of the provider's own domains loaded from the vault model,
- one retry on transient network failures, surfaced as a typed UpstreamError (never a raw
  curl traceback, never an auth error that would make the recovery policy open a browser),
- the (possibly rotated) jar written back into the credentials on exit, so the vault
  persists it.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal, Self

from curl_cffi import CurlMime
from curl_cffi.requests import AsyncSession
from curl_cffi.requests.exceptions import RequestException

from ian.domain.errors import UpstreamError
from ian.domain.models import Credentials

HttpMethod = Literal["GET", "POST", "PUT", "DELETE"]

# Bot-protection clearance cookies are issued to a browser that passed a check. Replaying
# them from a non-browser client is how challenge bypasses work, so IAN never sends them:
# the site's protection decides on its own, and IAN falls back to the real page.
PROTECTION_COOKIES = frozenset({"cf_clearance", "__cf_bm", "_cfuvid", "__cflb"})


class WebSession:
    def __init__(self, creds: Credentials, provider_name: str, domains: tuple[str, ...],
                 *, read_timeout: float = 120, headers: dict[str, str] | None = None):
        self.creds = creds
        self.provider_name = provider_name
        self.http = AsyncSession(impersonate="chrome", timeout=(15, read_timeout),
                                 headers=headers or {})
        pattern = re.compile("|".join(rf"(^|\.){re.escape(d)}$" for d in domains))
        for c in creds.cookies:
            if c["name"] in PROTECTION_COOKIES:
                continue
            if pattern.search((c.get("domain") or "").lstrip(".")):
                self.http.cookies.set(c["name"], c["value"], domain=c.get("domain", ""),
                                      path=c.get("path") or "/")

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        self.sync_back()
        await self.http.close()

    async def request(self, method: HttpMethod, url: str, **kw: Any) -> Any:
        """`multipart={"field": (filename, mime, bytes)}` uploads files (same as PageTransport)."""
        parts = kw.pop("multipart", None)
        for attempt in (1, 2):
            try:
                if parts:
                    mime = CurlMime()
                    for name, (filename, ctype, data) in parts.items():
                        mime.addpart(name=name, filename=filename, content_type=ctype, data=data)
                    kw["multipart"] = mime
                return await self.http.request(method, url, **kw)
            except RequestException as exc:
                if attempt == 2:
                    raise UpstreamError(
                        f"Network error talking to {self.provider_name}: "
                        f"{type(exc).__name__}", provider=self.creds.provider,
                        hint="Check the internet connection/DNS and retry.") from None
                await asyncio.sleep(2)
        raise AssertionError("unreachable")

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
