"""Measure the minimal-browser ChatGPT send ("send-only" ephemeral browser).

1. open IAN's ChatGPT profile off-screen; the site's own UI + sentinel SDK send the prompt
2. close the browser as soon as the server has registered the user message
3. find the conversation and wait for the answer over pure HTTP (no browser)
Checks: generation continues server-side after the early close; continuation in the same
thread. Prints timings and facts only.

Usage: uv run python tools/measure_chatgpt_ephemeral.py
"""

from __future__ import annotations

import asyncio
import json
import os
import time
import urllib.request

import websockets

os.environ.setdefault("IAN_CHROME_EXTRA_FLAGS",
                      "--window-position=-2400,-2400 --window-size=1280,900")

from ian.infrastructure.browser.cdp import _launch, profile_dir
from ian.infrastructure.security.vault import EncryptedFileVault
from ian.providers._sdk.web import WebSession

BASE = "https://chatgpt.com"
COMPOSER = "#prompt-textarea, div[contenteditable='true'].ProseMirror"
H = {"Origin": BASE, "Referer": BASE + "/"}
_ID = [0]


async def cdp(ws, method, params=None):
    _ID[0] += 1
    await ws.send(json.dumps({"id": _ID[0], "method": method, "params": params or {}}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == _ID[0]:
            return m.get("result", {})


async def ev(ws, expr):
    r = await cdp(ws, "Runtime.evaluate", {"expression": expr, "returnByValue": True})
    return r.get("result", {}).get("value")


def _leaf(conv_json: dict) -> dict:
    m = conv_json["mapping"][conv_json["current_node"]]["message"]
    text = "".join(p for p in m["content"].get("parts", []) if isinstance(p, str))
    return {"role": m["author"]["role"], "status": m.get("status"), "text": text}


async def send_via_ui(prompt: str, conv: str | None, http: WebSession, auth: dict) -> tuple:
    """Browser only for the send. Returns (conversation_id, timings)."""
    t0 = time.monotonic()
    before = {it["id"]: it.get("update_time") for it in (await http.request(
        "GET", f"{BASE}/backend-api/conversations?offset=0&limit=5&order=updated",
        headers=auth)).json()["items"]}
    browser = await _launch(f"{BASE}/c/{conv}" if conv else f"{BASE}/",
                            profile_dir("chatgpt", "default"), headless=False)
    marks: dict = {}
    found = conv
    try:
        page = None
        while page is None:
            pages = json.load(urllib.request.urlopen(browser.http_base + "/json"))
            page = next((p for p in pages if p["type"] == "page" and "chatgpt.com" in p["url"]),
                        None)
            await asyncio.sleep(0.3)
        async with websockets.connect(page["webSocketDebuggerUrl"], max_size=2**26) as ws:
            for _ in range(60):
                if await ev(ws, f"!!document.querySelector(\"{COMPOSER}\")"):
                    break
                await asyncio.sleep(0.5)
            marks["composer_s"] = round(time.monotonic() - t0, 1)
            await ev(ws, f"document.querySelector(\"{COMPOSER}\").focus()")
            await cdp(ws, "Input.insertText", {"text": prompt})
            await asyncio.sleep(0.5)
            for t in ("keyDown", "keyUp"):
                await cdp(ws, "Input.dispatchKeyEvent", {"type": t, "key": "Enter",
                                                         "code": "Enter",
                                                         "windowsVirtualKeyCode": 13})
            # Wait (over HTTP) until the server has registered the message.
            while time.monotonic() - t0 < 60:
                await asyncio.sleep(1)
                items = (await http.request(
                    "GET", f"{BASE}/backend-api/conversations?offset=0&limit=5&order=updated",
                    headers=auth)).json()["items"]
                changed = [it["id"] for it in items
                           if before.get(it["id"]) != it.get("update_time")]
                if (conv and conv in changed) or (not conv and changed):
                    found = conv or changed[0]
                    break
            marks["server_registered_s"] = round(time.monotonic() - t0, 1)
    finally:
        await browser.close()
    marks["browser_closed_s"] = round(time.monotonic() - t0, 1)
    return found, marks, t0


async def wait_answer_http(conv: str, http: WebSession, auth: dict, t0: float) -> dict:
    while time.monotonic() - t0 < 180:
        leaf = _leaf((await http.request("GET", f"{BASE}/backend-api/conversation/{conv}",
                                         headers=auth)).json())
        if leaf["role"] == "assistant" and leaf["status"] == "finished_successfully":
            return {**leaf, "answer_total_s": round(time.monotonic() - t0, 1)}
        await asyncio.sleep(1.5)
    return {"timeout": True}


async def main() -> None:
    creds = EncryptedFileVault().load("chatgpt", "default")
    async with WebSession(creds, "ChatGPT", ("chatgpt.com",), headers=H) as http:
        token = (await http.request("GET", f"{BASE}/api/auth/session")).json()["accessToken"]
        auth = {"Authorization": f"Bearer {token}"}
        conv, m1, t0 = await send_via_ui(
            "Recuerda este número secreto: 73914. Responde solo OK", None, http, auth)
        print("msg1 browser:", m1, "| conv found:", bool(conv))
        a1 = await wait_answer_http(conv, http, auth, t0) if conv else {}
        print("msg1 answer (HTTP, browser already closed):", a1)
        if conv:
            conv2, m2, t0 = await send_via_ui(
                "¿Cuál era el número secreto? Responde solo el número.", conv, http, auth)
            print("msg2 browser:", m2, "| same conversation:", conv2 == conv)
            print("msg2 answer (HTTP):", await wait_answer_http(conv, http, auth, t0))


if __name__ == "__main__":
    asyncio.run(main())
