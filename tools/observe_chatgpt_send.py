"""Observe the request ChatGPT's OWN UI builds when it sends (ground truth for options).

Opens IAN's ChatGPT profile with URL params, sends one normal message through the UI and
captures the POST body of /backend-api/f/conversation via the CDP Network domain.
Prints body fields only (message text redacted; headers — which carry tokens — never).
Usage: uv run python tools/observe_chatgpt_send.py "model=gpt-6-thinking&hints=search"
"""

from __future__ import annotations

import asyncio
import json
import sys

from ian.providers._sdk.page import ephemeral_page

COMPOSER = "#prompt-textarea, div[contenteditable='true'].ProseMirror"


async def main(query: str, prompt: str) -> None:
    async with ephemeral_page("chatgpt", "default", f"https://chatgpt.com/?{query}",
                              "chatgpt.com") as page:
        await page.cdp("Network.enable", {"maxPostDataSize": 2_000_000})
        await page.wait_for(f"!!document.querySelector({json.dumps(COMPOSER)})", 25, "composer")
        await asyncio.sleep(2)
        picker = await page.eval("[...document.querySelectorAll('button')].map(b=>b.innerText)"
                                 ".filter(t=>t&&t.length<40).slice(0,40)")
        print("visible buttons:", picker)
        await page.replace_text(COMPOSER, prompt)
        await asyncio.sleep(0.4)
        await page.press_enter()
        body = None
        deadline = asyncio.get_running_loop().time() + 40
        while asyncio.get_running_loop().time() < deadline:
            try:
                msg = json.loads(await asyncio.wait_for(page._ws.recv(), 5))
            except TimeoutError:
                continue
            if msg.get("method") == "Network.requestWillBeSent":
                req = msg["params"]["request"]
                if "/conversation" in req["url"] and req["method"] == "POST" and "prepare" not in req["url"] and "init" not in req["url"]:
                    body = req.get("postData")
                    if body is None:  # large bodies must be fetched separately
                        r = await page.cdp("Network.getRequestPostData",
                                           {"requestId": msg["params"]["requestId"]})
                        body = r.get("postData")
                    break
        if not body:
            print("no /f/conversation request observed")
            return
        data = json.loads(body)
        for m in data.get("messages", []):
            m.get("content", {})["parts"] = ["<redacted>"]
        print(json.dumps(data, ensure_ascii=False, indent=1)[:3000])
        await asyncio.sleep(3)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "",
                     sys.argv[2] if len(sys.argv) > 2 else "¿Qué día es hoy? Responde corto."))
