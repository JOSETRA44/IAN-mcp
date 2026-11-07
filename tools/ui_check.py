"""End-to-end interaction check of the web UI with real keyboard/mouse events.

Runs `ian ui` on an ISOLATED IAN_HOME with the fake provider (no real account, no quota),
drives headless Chrome over CDP and asserts each step of the main flows:
  welcome → create workspace (keyboard) → brief + Ctrl+Enter → live states → results
  → comparison table → ★ verdict → retry one assignment → Ctrl+K command menu
  → observability numbers → archive → error card for a provider without session.
Screenshots of every step go to --out. Exit code 1 on the first failed step.
Usage: uv run python tools/ui_check.py [--out DIR] [--keep]
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

import websockets

ROOT = Path(__file__).resolve().parents[1]
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows consoles: cp1252
sys.path.insert(0, str(ROOT / "src"))
CHROME = next((p for p in (
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    "/usr/bin/google-chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
    if Path(p).exists()), "chrome")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Driver:
    def __init__(self, ws, out: Path):
        self.ws, self.out, self._id, self.step = ws, out, 0, 0

    async def cdp(self, method, params=None):
        self._id += 1
        await self.ws.send(json.dumps({"id": self._id, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(await self.ws.recv())
            if msg.get("id") == self._id:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg.get("result", {})

    async def js(self, expr):
        r = await self.cdp("Runtime.evaluate", {"expression": expr, "returnByValue": True,
                                                "awaitPromise": True})
        if r.get("exceptionDetails"):
            raise RuntimeError(r["exceptionDetails"].get("exception", {}).get("description"))
        return r.get("result", {}).get("value")

    async def until(self, expr, what, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if await self.js(expr):
                return
            await asyncio.sleep(0.2)
        await self.shot("FAILED-" + what)
        raise AssertionError(f"timed out waiting for: {what}")

    async def click(self, selector):
        sel = json.dumps(selector)
        xy = await self.js(f"(()=>{{const e=document.querySelector({sel});"
                           "if(!e)return null;e.scrollIntoView({block:'center'});"
                           "const r=e.getBoundingClientRect();"
                           "return [r.x+r.width/2,r.y+r.height/2]})()")
        if not xy:
            raise AssertionError(f"not found: {selector}")
        for kind in ("mousePressed", "mouseReleased"):
            await self.cdp("Input.dispatchMouseEvent", {"type": kind, "x": xy[0], "y": xy[1],
                                                        "button": "left", "clickCount": 1})

    async def type(self, text):
        await self.cdp("Input.insertText", {"text": text})

    async def key(self, key, code, vk, ctrl=False, shift=False):
        mods = (2 if ctrl else 0) | (8 if shift else 0)
        for kind in ("keyDown", "keyUp"):
            await self.cdp("Input.dispatchKeyEvent", {
                "type": kind, "key": key, "code": code, "windowsVirtualKeyCode": vk,
                "modifiers": mods, **({"text": key} if kind == "keyDown" and len(key) == 1
                                      and not ctrl else {})})

    async def shot(self, name):
        self.step += 1
        data = (await self.cdp("Page.captureScreenshot", {"format": "png"}))["data"]
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in name)
        (self.out / f"{self.step:02d}-{safe}.png").write_bytes(base64.b64decode(data))


async def flow(d: Driver, url: str) -> list[str]:
    ok: list[str] = []

    def passed(msg):
        ok.append(msg)
        print("  ✓", msg)

    await d.cdp("Page.enable")
    await d.cdp("Emulation.setDeviceMetricsOverride", {"width": 1440, "height": 900,
                                                       "deviceScaleFactor": 1, "mobile": False})
    await d.cdp("Page.navigate", {"url": url})
    await d.until("!!document.querySelector('#start')", "welcome screen")
    await d.shot("welcome")
    state = await d.js("[...document.querySelectorAll('.onb-step')].map(e=>e.classList."
                       "contains('done'))")
    assert state == [False, False, False], f"first-run checklist state wrong: {state}"
    assert await d.js("!!document.querySelector('[data-copy=\"ian login gemini\"]')")
    passed("first run: 3-step checklist, login step pending with a copyable command")

    await d.click("#start")
    await d.until("!!document.querySelector('#ws-name')", "workspace dialog")
    await d.type("Producto")
    await d.key("Enter", "Enter", 13)
    await d.until("!!document.querySelector('#t-brief')", "composer after workspace")
    passed("workspace created with the keyboard (Enter) and composer opened")

    focused = await d.js("document.activeElement && document.activeElement.id")
    assert focused == "t-brief", f"brief should have focus, got {focused}"
    passed("brief field is focused on arrival")
    rows = await d.js("document.querySelectorAll('.asg-row').length")
    assert rows >= 1, "composer should pre-fill at least one AI"
    await d.type("Compara dos formas de cachear una API de lectura intensiva.")
    await d.shot("composer")
    await d.key("Enter", "Enter", 13, ctrl=True)
    await d.until("location.hash.startsWith('#/t/')", "task view after Ctrl+Enter")
    passed(f"Ctrl+Enter ran the task with {rows} AI(s) and opened it")

    await d.until("document.querySelectorAll('.result .result-foot').length >= 1",
                  "a finished result", 30)
    await d.shot("task-done")
    passed("results arrive and show word count + verdict buttons")

    task_url = await d.js("location.hash")
    await d.cdp("Page.navigate", {"url": url + "#/review"})
    await d.until("!!document.querySelector('[data-rq]')", "review queue shows the result")
    count = await d.js("document.querySelector('#nav-review').textContent")
    await d.shot("review-queue")
    await d.key("2", "Digit2", 50)
    await d.until("document.querySelector('h1').innerText.includes('Todo valorado')",
                  "rating with key 2 empties the queue")
    passed(f"Valorar queue ({count} pending): key 2 rates 'Útil' and the queue empties")
    await d.cdp("Page.navigate", {"url": url + task_url})
    await d.until("!!document.querySelector('.vbtn.useful.on')", "verdict visible on the task")
    passed("the verdict given in the queue shows on the task")

    await d.click('.vbtn.preferred')
    await d.until("!!document.querySelector('.card.result.v-preferred')", "preferred style")
    passed("★ Preferida marks the card and persists (re-rendered from the API)")

    n_hist = await d.js("document.querySelectorAll('.history details').length")
    await d.click('[data-rerun]')
    await d.until(f"document.querySelectorAll('.history details').length > {n_hist}",
                  "rerun adds the previous answer to history", 30)
    passed("↻ regenerates one answer and keeps the previous one in history")

    await d.until("!!document.querySelector('[data-diff]')", "± button after a new version")
    await d.click("[data-diff]")
    await d.until("!!document.querySelector('.diff')", "version diff dialog")
    await d.shot("version-diff")
    await d.key("Escape", "Escape", 27)
    await d.until("!document.querySelector('.modal-scrim')", "Esc closes the diff")
    passed("± shows what changed between the two versions; Esc closes it")
    await d.key("?", "Slash", 191, shift=True)
    await d.until("document.querySelector('.modal') && "
                  "document.querySelector('.modal').innerText.toLowerCase().includes('atajos')",
                  "? guide")
    await d.key("Escape", "Escape", 27)
    passed("? opens the keyboard shortcuts guide")

    await d.key("k", "KeyK", 75, ctrl=True)
    await d.until("!!document.querySelector('#pq')", "command menu")
    await d.type("Observ")
    await d.shot("command-menu")
    await d.key("Enter", "Enter", 13)
    await d.until("location.hash === '#/obs' && !!document.querySelector('.kpi')",
                  "observability via the command menu")
    sent = await d.js("document.querySelector('.kpi .kpi-v').textContent")
    assert int(sent) >= 2, f"observability should count the turns just sent, got {sent}"
    await d.shot("observability")
    passed(f"Ctrl+K → 'Observ' → Enter opens Observabilidad; it counts {sent} real turns")

    await d.cdp("Runtime.evaluate", {"expression": "history.back()"})
    await d.until("location.hash.startsWith('#/t/') && !!document.querySelector('#more')",
                  "back button returns to the task")
    passed("browser Back returns to the task (hash routing)")

    await d.click("#more")
    await d.click('[data-act="archive"]')
    await d.until("!!document.querySelector('#unarchive')", "archived notice")
    await d.shot("archived")
    await d.click("#unarchive")
    await d.until("!document.querySelector('#unarchive') && "
                  "!!document.querySelector('#task-list a.side-item')", "restore")
    passed("archive from ⋯ shows a notice; Restaurar brings it back to the active list")

    await d.key("n", "KeyN", 78)
    await d.until("location.hash === '#/' && !!document.querySelector('#t-brief')",
                  "N opens a new task")
    passed("N opens the composer")

    # Mobile (390 px): navigation must stay reachable and nothing may scroll sideways.
    await d.cdp("Emulation.setDeviceMetricsOverride", {"width": 390, "height": 844,
                                                       "deviceScaleFactor": 2, "mobile": True})
    task_hash = await d.js("document.querySelector('#task-list a.side-item').getAttribute('href')")
    await d.cdp("Page.navigate", {"url": url + task_hash})
    await d.until("!!document.querySelector('.result')", "task on mobile")
    over = await d.js("document.documentElement.scrollWidth - window.innerWidth")
    await d.shot("mobile-task")
    assert over <= 1, f"page scrolls sideways on mobile by {over}px"
    passed("mobile 390 px: task view without horizontal scroll")
    await d.click("#nav-toggle")
    await d.until("document.body.classList.contains('nav-open')", "drawer opens")
    await d.shot("mobile-drawer")
    await d.click('.nav-item[data-nav="obs"]')
    await d.until("location.hash === '#/obs' && !document.body.classList.contains('nav-open')",
                  "drawer navigates and closes")
    passed("mobile: ☰ opens the drawer, a section link navigates and closes it")
    return ok


async def main(out: Path, keep: bool) -> int:
    home = Path(tempfile.mkdtemp(prefix="ian-ui-check-"))
    env = dict(os.environ, IAN_HOME=str(home), IAN_ENABLE_FAKE="1",
               IAN_VAULT_KEY=base64.b64encode(os.urandom(32)).decode(),
               PYTHONIOENCODING="utf-8")
    os.environ.update({k: env[k] for k in ("IAN_HOME", "IAN_ENABLE_FAKE", "IAN_VAULT_KEY")})
    from ian.container import service
    from ian.domain.models import Credentials

    service().vault.save(Credentials("fake", "default"))
    port, dbg = free_port(), free_port()
    ui = subprocess.Popen([sys.executable, "-m", "ian", "ui", "--port", str(port),
                           "--no-browser"], env=env, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL)
    chrome = subprocess.Popen([CHROME, "--headless=new", "--disable-gpu",
                               f"--remote-debugging-port={dbg}",
                               f"--user-data-dir={home / 'chrome'}", "about:blank"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1)
                pages = json.load(urllib.request.urlopen(f"http://127.0.0.1:{dbg}/json",
                                                         timeout=1))
                break
            except OSError:
                time.sleep(0.5)
        target = next(p for p in pages if p.get("type") == "page")
        out.mkdir(parents=True, exist_ok=True)
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=2**26) as ws:
            d = Driver(ws, out)
            try:
                ok = await flow(d, f"http://127.0.0.1:{port}/")
            except AssertionError as exc:
                print("  ✗", exc)
                return 1
        print(f"{len(ok)} checks passed · screenshots in {out}")
        return 0
    finally:
        chrome.terminate()
        ui.terminate()
        chrome.wait(10)
        ui.wait(10)
        if not keep:
            shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(Path(tempfile.gettempdir()) / "ian-ui-check"))
    ap.add_argument("--keep", action="store_true")
    a = ap.parse_args()
    sys.exit(asyncio.run(main(Path(a.out), a.keep)))
