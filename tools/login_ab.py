"""A/B test of Google sign-in acceptance with a HUMAN typing (the only valid oracle).

Why: an oracle that types over CDP attached to the page is itself rejected by Google, so it
cannot discriminate launch variants (see docs/research/2026-11-05-login-rejection.md).

Each variant opens one dedicated, throwaway Chrome window. In it:
  1. click "Iniciar sesión" if you see a landing page,
  2. type the FAKE address printed below (no real account involved) and press Siguiente,
  3. close the window.
The verdict comes from the throwaway profile's History DB: /v3/signin/rejected present?

Usage:  uv run python tools/login_ab.py [variants]     e.g.  ... login_ab.py ian nlm plain
"""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import sqlite3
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
BARE = "https://accounts.google.com/ServiceLogin?continue=https://gemini.google.com/app"
PRODUCT = "https://gemini.google.com/app"
COMMON = ["--no-first-run", "--no-default-browser-check", "--disable-extensions"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def _poll_browser_cookies(prof: Path, proc: subprocess.Popen) -> None:
    """IAN's current behaviour: browser-target Storage.getCookies, new socket every 2 s."""
    pf = prof / "DevToolsActivePort"
    while not pf.exists() and proc.poll() is None:
        await asyncio.sleep(0.2)
    port, path = pf.read_text().split()[:2]
    while proc.poll() is None:
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}{path}") as ws:
                await ws.send(json.dumps({"id": 1, "method": "Storage.getCookies"}))
                await ws.recv()
        except OSError:
            return
        await asyncio.sleep(2)


async def _poll_page_url(port: int, proc: subprocess.Popen) -> None:
    """nlm's behaviour: page-target Runtime.enable + Runtime.evaluate(location.href) /0.5 s."""
    page = None
    for _ in range(50):
        try:
            targets = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json"))
            page = next(t for t in targets if t["type"] == "page")
            break
        except Exception:
            await asyncio.sleep(0.3)
    if not page:
        return
    try:
        async with websockets.connect(page["webSocketDebuggerUrl"]) as ws:
            i = 0
            while proc.poll() is None:
                for method, params in (("Runtime.enable", {}),
                                       ("Runtime.evaluate", {"expression": "location.href"})):
                    i += 1
                    await ws.send(json.dumps({"id": i, "method": method, "params": params}))
                    while json.loads(await ws.recv()).get("id") != i:
                        pass
                await asyncio.sleep(0.5)
    except Exception:
        return


async def variant(name: str) -> tuple[str, str, list[str]]:
    prof = Path(tempfile.mkdtemp(prefix=f"ian_ab_{name}_"))
    chrome = find_chrome()
    poller = None
    if name == "ian":  # exactly what `ian login` did
        proc = subprocess.Popen([chrome, f"--user-data-dir={prof}", "--remote-debugging-port=0",
                                 *COMMON, BARE],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        poller = _poll_browser_cookies(prof, proc)
    elif name == "nlm":  # exactly what notebooklm-mcp-cli 0.13-0.16 does (Gemini URL)
        port = _free_port()
        proc = subprocess.Popen([chrome, f"--remote-debugging-port={port}", *COMMON,
                                 f"--user-data-dir={prof}",
                                 f"--remote-allow-origins=http://127.0.0.1:{port}"],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        for _ in range(60):
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{port}/json/new?{urllib.parse.quote(PRODUCT, safe='')}",
                    method="PUT")
                urllib.request.urlopen(req, timeout=5)
                break
            except Exception:
                await asyncio.sleep(0.5)
        poller = _poll_page_url(port, proc)
    elif name == "ian-product":  # IAN launch, but enter through the product page
        proc = subprocess.Popen([chrome, f"--user-data-dir={prof}", "--remote-debugging-port=0",
                                 *COMMON, PRODUCT],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        poller = _poll_browser_cookies(prof, proc)
    elif name == "ian-nopoll":  # IAN launch, bare URL, no CDP client at all
        proc = subprocess.Popen([chrome, f"--user-data-dir={prof}", "--remote-debugging-port=0",
                                 *COMMON, BARE],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    elif name == "plain":  # control: no debugging flag at all
        proc = subprocess.Popen([chrome, f"--user-data-dir={prof}", *COMMON, BARE],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        raise SystemExit(f"unknown variant {name}")

    print(f"\n▶ [{name}] window open. Type  {FAKE}  → Siguiente, then CLOSE the window.")
    if poller:
        task = asyncio.create_task(poller)
    while proc.poll() is None:
        await asyncio.sleep(0.5)
    if poller:
        task.cancel()
    time.sleep(1.5)
    return name, *_verdict(prof)


def _verdict(prof: Path) -> tuple[str, list[str]]:
    hist = prof / "Default" / "History"
    if not hist.exists():
        return "no-history", []
    tmp = Path(tempfile.mktemp(suffix=".sqlite"))
    shutil.copy(hist, tmp)
    urls = [u for (u,) in sqlite3.connect(tmp).execute("select url from urls order by id")]
    path = [urllib.parse.urlsplit(u).path for u in urls if "accounts.google." in u]
    if any(p.endswith("/rejected") for p in path):
        return "REJECTED", path
    if any("/identifier" in p for p in path):
        return "accepted (identifier reached, no rejection)", path
    return "inconclusive (never reached the email step)", path


async def main(names: list[str]) -> None:
    results = [await variant(n) for n in names]
    print("\n=== results ===")
    for name, verdict, path in results:
        print(f"{name:12} {verdict:45} {path[-4:]}")


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:] or ["ian", "nlm", "ian-product", "ian-nopoll", "plain"]))
