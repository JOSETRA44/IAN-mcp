"""Provider SDK: one request interface, two transports.

`WebSession` (direct HTTP) and `PageTransport` (the same request issued by `fetch()` from
inside the provider's real page, in IAN's dedicated profile) expose the same surface:
`await t.request(method, url, json=..., data=..., params=..., headers=...)` and `t.creds`.
Adapters are written once against that surface.

`with_page_fallback` runs an adapter step over HTTP and, if the site answers with a browser
challenge (Cloudflare "Just a moment…"), runs it again from inside the page. That is not a
bypass: the challenge is evaluated on — and the request is sent by — a real browser. IAN
never copies a clearance cookie out of the browser into its HTTP client. After a challenge,
HTTP is skipped for a cool-down so the site is not hammered.
"""

from __future__ import annotations

import asyncio
import base64
import json
import time
import urllib.parse
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

from ian.domain.errors import Challenge, UpstreamError
from ian.domain.models import Credentials, ProviderInfo
from ian.providers._sdk.page import Page, ephemeral_page

# Headers a page cannot (or must not) set itself — the browser owns them.
_BROWSER_OWNED = {"origin", "referer", "cookie", "user-agent", "host", "content-length",
                  "accept-encoding", "connection"}
HTTP_COOLDOWN_S = 30 * 60


class Transport(Protocol):
    creds: Credentials

    async def request(self, method: Any, url: str, **kw: Any) -> Any: ...


class PageResponse:
    """Minimal response object compatible with what adapters use from curl_cffi."""

    def __init__(self, url: str, status: int, headers: dict[str, str], body: bytes):
        self.url, self.status_code, self.content = url, status, body
        self.headers = {k.lower(): v for k, v in headers.items()}

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.content or b"null")


_FETCH_JS = """(async (a) => {
  let body = a.body;
  if (a.multipart) { body = new FormData();
    for (const [name, f] of Object.entries(a.multipart)) {
      const bin = Uint8Array.from(atob(f.b64), c => c.charCodeAt(0));
      body.append(name, new Blob([bin], {type: f.mime}), f.filename); } }
  const r = await fetch(a.url, {method: a.method, headers: a.headers, body,
                                credentials: 'include'});
  const ct = r.headers.get('content-type') || '';
  const headers = {}; r.headers.forEach((v, k) => { headers[k] = v; });
  let text = null, b64 = null;
  if (/json|text|event-stream|javascript|xml/.test(ct) || !ct) { text = await r.text(); }
  else { const buf = new Uint8Array(await r.arrayBuffer()); let s = '';
         for (let i = 0; i < buf.length; i += 0x8000)
           s += String.fromCharCode.apply(null, buf.subarray(i, i + 0x8000));
         b64 = btoa(s); }
  return {status: r.status, headers, text, b64, url: r.url};
})"""


class PageTransport:
    def __init__(self, creds: Credentials, page: Page):
        self.creds, self.page = creds, page

    async def request(self, method: Any, url: str, *, json: Any = None, data: Any = None,
                      params: dict[str, Any] | None = None,
                      headers: dict[str, str] | None = None,
                      multipart: dict[str, tuple[str, str, bytes]] | None = None,
                      **_: Any) -> PageResponse:
        if params:
            sep = "&" if "?" in url else "?"
            url = url + sep + urllib.parse.urlencode(params)
        hdrs = {k: v for k, v in (headers or {}).items() if k.lower() not in _BROWSER_OWNED}
        body = None
        if json is not None:
            body = _json_dumps(json)
            hdrs.setdefault("Content-Type", "application/json")
        elif isinstance(data, dict):
            body = urllib.parse.urlencode(data)
            hdrs.setdefault("Content-Type", "application/x-www-form-urlencoded;charset=utf-8")
        elif data is not None:
            body = data
        mp = {k: {"filename": fn, "mime": mt, "b64": base64.b64encode(data).decode()}
              for k, (fn, mt, data) in (multipart or {}).items()} or None
        arg = _json_dumps({"url": url, "method": method, "headers": hdrs, "body": body,
                           "multipart": mp})
        r = await self.page.eval(f"{_FETCH_JS}({arg})", await_promise=True)
        raw = (r.get("text") or "").encode() if r.get("b64") is None else \
            base64.b64decode(r["b64"])
        return PageResponse(r.get("url", url), int(r["status"]), r.get("headers") or {}, raw)


def _json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


async def with_page_fallback[T](info: ProviderInfo, creds: Credentials,
                                http_factory: Callable[[Credentials], Any],
                                step: Callable[[Transport], Awaitable[T]],
                                *, host: str, ready_js: str | None = None) -> T:
    """Run `step` over HTTP; on a browser challenge, run it from inside the real page."""
    blocked_until = float(creds.tokens.get("http_blocked_until", "0"))
    if time.time() >= blocked_until:
        try:
            async with http_factory(creds) as http:
                return await step(http)
        except Challenge:
            creds.tokens["http_blocked_until"] = str(time.time() + HTTP_COOLDOWN_S)
    async with ephemeral_page(info.id, creds.account, info.home_url, host) as page:
        for attempt in (1, 2):
            try:
                await _wait_page_ready(page, host, ready_js)
                return await step(PageTransport(creds, page))
            except Challenge:
                # Measured: the in-browser check is intermittent; one reload usually clears it.
                if attempt == 2:
                    raise
                await page.cdp("Page.reload", {"ignoreCache": False})
                await asyncio.sleep(3)
        raise AssertionError("unreachable")


async def _wait_page_ready(page: Page, host: str, ready_js: str | None) -> None:
    check = ready_js or (f"document.readyState === 'complete' && location.host.endsWith("
                         f"{json.dumps(host)}) && !/just a moment|un momento/i.test("
                         f"document.title)")
    try:
        await page.wait_for(check, 45, f"{host} to load in the browser")
    except UpstreamError:
        title = await page.eval("document.title")
        raise Challenge(f"{host} kept showing a browser check ({title!r}) even in a real "
                        "browser window.", hint=f"Open {host} once in a normal browser, "
                        "complete any check, then retry.") from None
