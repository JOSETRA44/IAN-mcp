"""Provider SDK: an EPHEMERAL page in the provider's dedicated IAN profile.

For services whose *send* path is gated by client-side security controls (ChatGPT's
sentinel: proof-of-work, Turnstile, session observer). The site's own UI and unmodified
scripts do the sending; IAN only types, attaches files and presses Enter, exactly like a
user. Everything else (ids, answers, history, files) is read over HTTP by the adapter, and
the browser is closed as soon as the server has registered the message.

Measured cost for ChatGPT (docs/research/2026-11-05-chatgpt-http.md): ~6-8 s of Chrome per
send; headless is challenged by the site, so the window is placed off-screen instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import time
import urllib.request
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import websockets

from ian.domain.errors import Challenge, NeedsUser, UpstreamError
from ian.infrastructure.browser.cdp import _launch, profile_dir

OFFSCREEN = "--window-position=-2400,-2400 --window-size=1280,900"


class Page:
    def __init__(self, ws: Any):
        self._ws = ws
        self._id = 0

    async def cdp(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        await self._ws.send(json.dumps({"id": self._id, "method": method,
                                        "params": params or {}}))
        while True:
            msg = json.loads(await self._ws.recv())
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise UpstreamError(f"browser command {method} failed: {msg['error']}")
                return msg.get("result", {})

    async def eval(self, expression: str, *, await_promise: bool = False) -> Any:
        r = await self.cdp("Runtime.evaluate", {"expression": expression,
                                                "returnByValue": True,
                                                "awaitPromise": await_promise})
        if r.get("exceptionDetails"):
            detail = r["exceptionDetails"].get("exception", {}).get("description", "")
            raise UpstreamError(f"in-page script failed: {detail[:200]}")
        return r.get("result", {}).get("value")

    async def wait_for(self, expression: str, timeout: float, what: str) -> Any:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            value = await self.eval(expression)
            if value:
                return value
            await asyncio.sleep(0.4)
        raise UpstreamError(f"timed out after {timeout:.0f}s waiting for {what}")

    async def replace_text(self, selector: str, text: str) -> None:
        """Clear the field first: sites keep unsent drafts and would append to them."""
        sel = json.dumps(selector)
        await self.eval(f"(()=>{{const e=document.querySelector({sel});e.focus();"
                        f"document.execCommand('selectAll');document.execCommand('delete')}})()")
        await self.cdp("Input.insertText", {"text": text})

    async def attach_files(self, selector: str, files: list[Path]) -> None:
        doc = await self.cdp("DOM.getDocument", {"depth": -1, "pierce": True})
        node = await self.cdp("DOM.querySelector", {"nodeId": doc["root"]["nodeId"],
                                                    "selector": selector})
        if not node.get("nodeId"):
            raise UpstreamError(f"file input '{selector}' not found on the page")
        await self.cdp("DOM.setFileInputFiles", {"nodeId": node["nodeId"],
                                                 "files": [str(f.resolve()) for f in files]})

    async def center_of(self, element_js: str) -> tuple[float, float] | None:
        """Viewport centre of the element `element_js` evaluates to (None if absent)."""
        xy = await self.eval("(()=>{const e=" + element_js + ";if(!e)return null;"
                             "const r=e.getBoundingClientRect();"
                             "return [r.x+r.width/2,r.y+r.height/2]})()")
        return (xy[0], xy[1]) if xy else None

    async def click_at(self, xy: tuple[float, float]) -> None:
        """A real (trusted) pointer click — menus built on pointer events ignore
        synthetic element.click()."""
        x, y = xy
        await self.cdp("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
        for kind in ("mousePressed", "mouseReleased"):
            await self.cdp("Input.dispatchMouseEvent", {"type": kind, "x": x, "y": y,
                                                        "button": "left", "clickCount": 1})

    async def press_enter(self) -> None:
        for kind in ("keyDown", "keyUp"):
            await self.cdp("Input.dispatchKeyEvent", {"type": kind, "key": "Enter",
                                                      "code": "Enter",
                                                      "windowsVirtualKeyCode": 13})

    async def body_text(self, limit: int = 4000) -> str:
        return (await self.eval("document.body ? document.body.innerText : ''") or "")[:limit]


@contextlib.asynccontextmanager
async def ephemeral_page(provider: str, account: str, url: str, host: str
                         ) -> AsyncIterator[Page]:
    """Open `url` in the provider's dedicated profile (off-screen), yield its page, close."""
    previous = os.environ.get("IAN_CHROME_EXTRA_FLAGS")
    os.environ["IAN_CHROME_EXTRA_FLAGS"] = f"{previous or ''} {OFFSCREEN}".strip()
    try:
        browser = await _launch(url, profile_dir(provider, account), headless=False)
    finally:
        if previous is None:
            os.environ.pop("IAN_CHROME_EXTRA_FLAGS", None)
        else:
            os.environ["IAN_CHROME_EXTRA_FLAGS"] = previous
    try:
        target = None
        deadline = time.monotonic() + 20
        while target is None and time.monotonic() < deadline:
            with contextlib.suppress(OSError):
                pages = json.load(urllib.request.urlopen(browser.http_base + "/json", timeout=3))
                target = next((p for p in pages if p.get("type") == "page"
                               and host in p.get("url", "")), None)
            if target is None:
                await asyncio.sleep(0.3)
        if target is None:
            raise UpstreamError(f"the {host} page did not open")
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=2**26) as ws:
            yield Page(ws)
    finally:
        await browser.close()


def classify_page(body: str, provider: str, login_hint: str) -> None:
    """Typed errors for the states a human would see instead of the composer."""
    low = body.lower()
    if any(k in low for k in ("verify you are human", "verifica que eres humano",
                              "just a moment", "checking your browser")):
        raise Challenge("The site is showing a security challenge.", provider=provider,
                        hint="IAN does not solve challenges. Open the site normally, then retry.")
    if any(k in low for k in ("log in", "iniciar sesión", "sign up", "registrarse")) and \
            "chat" not in low[:400]:
        raise NeedsUser("The dedicated profile is signed out.", hint=login_hint,
                        provider=provider)
