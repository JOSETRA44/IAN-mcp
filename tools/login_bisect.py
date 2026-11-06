"""Automated bisection of the Chrome launch factors behind Google's sign-in rejection.

Oracle: types a NON-EXISTENT address over CDP and reads where Google sends the flow.
It is only trusted after calibration: the nlm-style launch must be ACCEPTED and the
IAN-style launch REJECTED (matching the human-typed A/B results in login_ab.py).

Factors:  port   = "0" (ephemeral) | "fixed"
          origin = with/without --remote-allow-origins
          start  = "arg" (URL on the command line) | "new" (PUT /json/new after start)
          stdio  = "devnull" | "pipe" (+ CREATE_NEW_PROCESS_GROUP)
Usage: uv run python tools/login_bisect.py
"""

from __future__ import annotations

import asyncio
import itertools
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

import websockets

from ian.infrastructure.browser.cdp import find_chrome

FAKE = "ian.diag.nonexistent.84716205@gmail.com"
URL = "https://accounts.google.com/ServiceLogin?continue=https://gemini.google.com/app"
_ID = [0]


async def _cdp(ws, method, params=None):
    _ID[0] += 1
    await ws.send(json.dumps({"id": _ID[0], "method": method, "params": params or {}}))
    while True:
        m = json.loads(await ws.recv())
        if m.get("id") == _ID[0]:
            return m.get("result", {})


async def _ev(ws, expr):
    r = await _cdp(ws, "Runtime.evaluate", {"expression": expr, "returnByValue": True})
    return r.get("result", {}).get("value")


def _port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def trial(port_mode: str, origin: bool, start: str, stdio: str) -> str:
    prof = Path(tempfile.mkdtemp(prefix="ian_bisect_"))
    port = 0 if port_mode == "0" else _port()
    args = [find_chrome(), f"--remote-debugging-port={port}", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={prof}"]
    if origin:
        args.append(f"--remote-allow-origins=http://127.0.0.1:{port}" if port else
                    "--remote-allow-origins=*")
    if start == "arg":
        args.append(URL)
    kw: dict = ({"stdout": subprocess.PIPE, "stderr": subprocess.PIPE,
                 "creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
                if stdio == "pipe" else
                {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL})
    proc = subprocess.Popen(args, **kw)
    try:
        if port == 0:
            pf = prof / "DevToolsActivePort"
            for _ in range(100):
                if pf.exists():
                    break
                time.sleep(0.2)
            time.sleep(0.3)
            port = int(pf.read_text().split()[0])
        base = f"http://127.0.0.1:{port}"
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/json/version", timeout=2)
                break
            except Exception:
                await asyncio.sleep(0.3)
        if start == "new":
            req = urllib.request.Request(f"{base}/json/new?{urllib.parse.quote(URL, safe='')}",
                                         method="PUT")
            urllib.request.urlopen(req, timeout=10)
        await asyncio.sleep(2)
        pages = [t for t in json.load(urllib.request.urlopen(base + "/json"))
                 if t["type"] == "page" and "accounts.google" in t["url"]]
        if not pages:
            return "no-page"
        async with websockets.connect(pages[0]["webSocketDebuggerUrl"], max_size=2**26) as ws:
            for _ in range(30):
                if await _ev(ws, "(()=>{const i=document.querySelector('#identifierId');"
                                 "if(i){i.focus();return true}return false})()"):
                    break
                await asyncio.sleep(1)
            else:
                return "no-email-field"
            await asyncio.sleep(1.5)
            await _cdp(ws, "Input.insertText", {"text": FAKE})
            await asyncio.sleep(0.8)
            await _ev(ws, "document.querySelector('#identifierNext button')?.click()")
            for _ in range(20):
                await asyncio.sleep(1)
                href = await _ev(ws, "location.href") or ""
                if "/rejected" in href:
                    return "REJECTED"
                text = await _ev(ws, "document.body.innerText") or ""
                if any(k in text for k in ("No se ha encontrado", "No se ha podido encontrar",
                                           "Couldn't find", "Introduce un correo")):
                    return "accepted"
            path = urllib.parse.urlsplit(await _ev(ws, "location.href") or "").path
            return f"not-rejected ({path}): {text[:140]!r}"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        shutil.rmtree(prof, ignore_errors=True)


async def main() -> None:
    nlm = ("fixed", True, "new", "pipe")
    ian = ("0", False, "arg", "devnull")
    print("calibration:")
    for label, cfg in (("nlm-style", nlm), ("ian-style", ian)):
        print(f"  {label:10} {cfg} -> {await trial(*cfg)}")
    if "--full" in sys.argv:
        print("factorial:")
        for cfg in itertools.product(("0", "fixed"), (False, True), ("arg", "new"),
                                     ("devnull", "pipe")):
            print(f"  {cfg} -> {await trial(*cfg)}")


if __name__ == "__main__":
    asyncio.run(main())
