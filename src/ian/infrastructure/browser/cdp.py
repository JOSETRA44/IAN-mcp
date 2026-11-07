"""Short-lived Chrome over the DevTools protocol — the `mint` rung and `ian login`.

Principles:
- Always a DEDICATED profile under IAN_HOME/profiles/<provider>/<account>. Never the
  user's everyday profile: Chrome 136+ refuses remote debugging on the default
  profile anyway, and sharing it is what made rotation log the user out.
- The browser lives for seconds (mint) or until the user finishes signing in (login),
  then IAN closes it. Nothing keeps Chrome running.
- No stealth patches, no password storage, no captcha solving: the user signs in.

Only the browser-level endpoint is used (Storage.getCookies), so no page JS runs.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

import websockets

from ian.domain.errors import NeedsUser
from ian.domain.models import Credentials, ProviderInfo
from ian.infrastructure import paths

_CANDIDATES = [
    # Windows
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    # macOS
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    # Linux / anything on PATH
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
    "microsoft-edge", "microsoft-edge-stable", "brave-browser",
]


def find_chrome() -> str:
    """IAN_CHROME (env or config.toml) wins; read at call time, not at import."""
    for c in [os.environ.get("IAN_CHROME", ""), *_CANDIDATES]:
        if c and (Path(c).exists() or shutil.which(c)):
            return shutil.which(c) or c
    raise NeedsUser("No Chrome/Edge/Chromium found.",
                    hint="Install Chrome, or point IAN at it: `ian config set chrome <path>`.")


def profile_dir(provider: str, account: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in account)
    d = paths.profiles_dir() / provider / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


class _Browser:
    def __init__(self, proc: subprocess.Popen[bytes], ws_url: str, http_base: str):
        self.proc, self.ws_url, self.http_base, self._id = proc, ws_url, http_base, 0

    def page_urls(self) -> list[str]:
        """Open tab URLs via the HTTP endpoint (no page attach)."""
        try:
            return [t["url"] for t in _http_json(self.http_base + "/json") if t["type"] == "page"]
        except OSError:
            return []

    async def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with websockets.connect(self.ws_url, max_size=64 * 2**20) as ws:
            self._id += 1
            await ws.send(json.dumps({"id": self._id, "method": method, "params": params or {}}))
            while True:
                msg = json.loads(await ws.recv())
                if msg.get("id") == self._id:
                    if "error" in msg:
                        raise RuntimeError(f"CDP {method}: {msg['error']}")
                    return msg.get("result", {})

    async def cookies(self) -> list[dict[str, Any]]:
        return (await self.call("Storage.getCookies")).get("cookies", [])

    async def close(self) -> None:
        with contextlib.suppress(Exception):
            await self.call("Browser.close")
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _drain(stream: Any) -> None:
    # Chrome logs to stdout/stderr; an unread PIPE would eventually block it.
    for _ in iter(lambda: stream.read(4096), b""):
        pass


def _http_json(url: str, method: str = "GET", timeout: float = 5) -> Any:
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:  # loopback only
        return json.loads(r.read() or b"null")


async def _launch(url: str, profile: Path, *, headless: bool) -> _Browser:
    """Launch exactly like the configuration Google accepted in the human-typed A/B test
    (tools/login_ab.py, 2026-11-05): fixed port + --remote-allow-origins, NO start URL on
    the command line, the page opened afterwards with PUT /json/new, PIPE'd stdio in a new
    process group. Every variant with an ephemeral port and a command-line URL was
    rejected at Google's identifier step ("this browser may not be secure")."""
    port = _free_port()
    args = [find_chrome(), f"--remote-debugging-port={port}", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", f"--user-data-dir={profile}",
            f"--remote-allow-origins=http://127.0.0.1:{port}",
            *os.environ.get("IAN_CHROME_EXTRA_FLAGS", "").split()]
    if headless:
        args.append("--headless=new")
    proc = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
    for stream in (proc.stdout, proc.stderr):
        threading.Thread(target=_drain, args=(stream,), daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 30
    version = None
    while version is None:
        if proc.poll() is not None or time.monotonic() > deadline:
            raise NeedsUser("Chrome did not start (is that profile already open?).",
                            hint="Close any IAN login window for this account and retry.")
        try:
            version = _http_json(base + "/json/version", timeout=1)
        except OSError:
            await asyncio.sleep(0.3)
    _http_json(f"{base}/json/new?{urllib.parse.quote(url, safe='')}", method="PUT", timeout=15)
    return _Browser(proc, version["webSocketDebuggerUrl"], base)


def _signed_in(info: ProviderInfo, cookies: list[dict[str, Any]]) -> bool:
    """Every required cookie present. A trailing '*' is a prefix match (chunked cookies,
    e.g. ChatGPT's `__Secure-next-auth.session-token.0/.1`)."""
    names = {c["name"] for c in cookies}

    def present(required: str) -> bool:
        if required.endswith("*"):
            return any(n.startswith(required[:-1]) for n in names)
        return required in names

    return all(present(n) for n in info.auth_cookies) if info.auth_cookies else bool(cookies)


def _to_creds(info: ProviderInfo, account: str, cookies: list[dict[str, Any]],
              minted_by: str) -> Credentials:
    keep = [{k: c.get(k) for k in ("name", "value", "domain", "path", "expires", "secure",
                                    "httpOnly")} for c in cookies]
    return Credentials(provider=info.id, account=account, cookies=keep, owner="ian",
                       minted_by=minted_by)


async def interactive_login(info: ProviderInfo, account: str, timeout_s: int = 600,
                            on_wait: Any = None) -> Credentials:
    """Open the dedicated profile visibly at the PRODUCT page (it redirects to its own
    sign-in); return once the user is signed in and back on the product."""
    browser = await _launch(info.home_url, profile_dir(info.id, account), headless=False)
    product_host = urllib.parse.urlsplit(info.home_url).hostname
    try:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if browser.proc.poll() is not None:
                raise NeedsUser("The login window was closed before signing in.",
                                hint=f"Run `ian login {info.id}` again.", provider=info.id)
            back_on_product = any(urllib.parse.urlsplit(u).hostname == product_host
                                  for u in browser.page_urls())
            cookies = await browser.cookies() if back_on_product else []
            if back_on_product and _signed_in(info, cookies):
                await asyncio.sleep(4)  # let post-login redirects settle the final jar
                return _to_creds(info, account, await browser.cookies(), "cdp-chrome")
            if on_wait:
                on_wait()
            await asyncio.sleep(2)
        raise NeedsUser("Timed out waiting for sign-in.", hint=f"Run `ian login {info.id}`.",
                        provider=info.id)
    finally:
        await browser.close()


async def read_profile_session(info: ProviderInfo, account: str,
                               minted_by: str = "plain-chrome") -> Credentials:
    """Read the session a dedicated profile already holds: headless, no navigation, a few
    seconds, then closed. Nobody is signing in while DevTools is attached."""
    browser = await _launch("about:blank", profile_dir(info.id, account), headless=True)
    try:
        cookies = await browser.cookies()
    finally:
        await browser.close()
    if not _signed_in(info, cookies):
        raise NeedsUser(f"No signed-in {info.name} session found in IAN's profile.",
                        hint=f"Run `ian login {info.id}` and finish signing in before closing "
                             "the window.", provider=info.id)
    return _to_creds(info, account, cookies, minted_by)


async def plain_login(info: ProviderInfo, account: str, timeout_s: int = 900) -> Credentials:
    """Open the dedicated profile as a completely normal browser (no debugging port, no
    automation), wait until the user closes it, then read the session it holds."""
    profile = profile_dir(info.id, account)
    proc = subprocess.Popen([find_chrome(), f"--user-data-dir={profile}", "--no-first-run",
                             "--no-default-browser-check", info.home_url],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + timeout_s
    while proc.poll() is None:
        if time.monotonic() > deadline:
            proc.terminate()
            raise NeedsUser("Timed out waiting for the login window to be closed.",
                            hint=f"Run `ian login {info.id}` again.", provider=info.id)
        await asyncio.sleep(1)
    await asyncio.sleep(2)  # let Chrome release the profile lock
    return await read_profile_session(info, account)


class CdpMinter:
    """SessionMinter: headless pass over the dedicated profile to re-issue cookies
    (e.g. Google's PSIDTS), then the browser is closed."""

    def __init__(self, settle_s: float = 8.0):
        self.settle_s = settle_s

    def available(self, provider: str, account: str) -> bool:
        d = profile_dir(provider, account)
        try:
            find_chrome()
        except NeedsUser:
            return False
        return (d / "Default").exists() and os.environ.get("IAN_DISABLE_MINT") != "1"

    async def mint(self, info: ProviderInfo, creds: Credentials) -> Credentials:
        browser = await _launch(info.home_url, profile_dir(info.id, creds.account),
                                headless=True)
        try:
            await asyncio.sleep(self.settle_s)
            cookies = await browser.cookies()
        finally:
            await browser.close()
        if not _signed_in(info, cookies):
            raise NeedsUser(f"The saved {info.name} profile is signed out.",
                            hint=f"Ask the user to run `ian login {info.id}`.", provider=info.id)
        fresh = _to_creds(info, creds.account, cookies, "cdp-chrome-mint")
        fresh.tokens = {}  # page tokens must be re-scraped against the new jar
        return fresh
