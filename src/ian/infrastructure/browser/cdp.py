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
import subprocess
import time
from pathlib import Path
from typing import Any

import websockets

from ian.domain.errors import NeedsUser
from ian.domain.models import Credentials, ProviderInfo
from ian.infrastructure import paths

_CANDIDATES = [
    os.environ.get("IAN_CHROME", ""),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome", "chromium", "chromium-browser", "microsoft-edge",
]


def find_chrome() -> str:
    for c in _CANDIDATES:
        if c and (Path(c).exists() or shutil.which(c)):
            return shutil.which(c) or c
    raise NeedsUser("No Chrome/Edge found.", hint="Install Chrome or set IAN_CHROME to its path.")


def profile_dir(provider: str, account: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in account)
    d = paths.profiles_dir() / provider / safe
    d.mkdir(parents=True, exist_ok=True)
    return d


class _Browser:
    def __init__(self, proc: subprocess.Popen[bytes], ws_url: str):
        self.proc, self.ws_url, self._id = proc, ws_url, 0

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


async def _launch(url: str, profile: Path, *, headless: bool) -> _Browser:
    port_file = profile / "DevToolsActivePort"
    port_file.unlink(missing_ok=True)
    args = [find_chrome(), f"--user-data-dir={profile}", "--remote-debugging-port=0",
            "--no-first-run", "--no-default-browser-check", "--disable-extensions",
            *os.environ.get("IAN_CHROME_EXTRA_FLAGS", "").split()]
    if headless:
        args.append("--headless=new")
    proc = subprocess.Popen([*args, url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while not port_file.exists():  # Chrome writes "<port>\n<browser ws path>" when ready
        if proc.poll() is not None or time.monotonic() > deadline:
            raise NeedsUser("Chrome did not start (is that profile already open?).",
                            hint="Close any IAN login window for this account and retry.")
        await asyncio.sleep(0.2)
    await asyncio.sleep(0.2)
    port, path = port_file.read_text().split()[:2]
    return _Browser(proc, f"ws://127.0.0.1:{port}{path}")


def _signed_in(info: ProviderInfo, cookies: list[dict[str, Any]]) -> bool:
    names = {c["name"] for c in cookies}
    return all(n in names for n in info.auth_cookies) if info.auth_cookies else bool(cookies)


def _to_creds(info: ProviderInfo, account: str, cookies: list[dict[str, Any]],
              minted_by: str) -> Credentials:
    keep = [{k: c.get(k) for k in ("name", "value", "domain", "path", "expires", "secure",
                                    "httpOnly")} for c in cookies]
    return Credentials(provider=info.id, account=account, cookies=keep, owner="ian",
                       minted_by=minted_by)


async def interactive_login(info: ProviderInfo, account: str, timeout_s: int = 600,
                            on_wait: Any = None) -> Credentials:
    """Open the dedicated profile visibly; return once the user has signed in."""
    browser = await _launch(info.login_url, profile_dir(info.id, account), headless=False)
    try:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if browser.proc.poll() is not None:
                raise NeedsUser("The login window was closed before signing in.",
                                hint=f"Run `ian login {info.id}` again.", provider=info.id)
            cookies = await browser.cookies()
            if _signed_in(info, cookies):
                await asyncio.sleep(4)  # let post-login redirects settle the final jar
                return _to_creds(info, account, await browser.cookies(), "cdp-chrome")
            if on_wait:
                on_wait()
            await asyncio.sleep(2)
        raise NeedsUser("Timed out waiting for sign-in.", hint=f"Run `ian login {info.id}`.",
                        provider=info.id)
    finally:
        await browser.close()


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
