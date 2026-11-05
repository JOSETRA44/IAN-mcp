"""End-to-end: spawn `ian mcp` over stdio exactly like an agent CLI would, then call tools.

Usage: uv run python tools/e2e_mcp.py <provider> "<prompt>" [--continue "<prompt2>"]
Environment (IAN_HOME, IAN_VAULT_KEY, IAN_ENABLE_FAKE) is passed through to the server.
"""

import asyncio
import json
import os
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def _payload(res) -> dict:
    if res.structured_content is not None:
        return res.structured_content
    return {"text": res.content[0].text if res.content else ""}


async def main(provider: str, prompt: str, follow_up: str | None) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "ian", "mcp"],
                                   env=dict(os.environ))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        tools = await s.list_tools()
        print("tools:", [t.name for t in tools.tools])
        prov = _payload(await s.call_tool("ian_providers", {}))
        print("providers:", [(p["id"], p["logged_in"]) for p in prov["providers"]])
        r1 = await s.call_tool("ian_ask", {"provider": provider, "prompt": prompt,
                                           "response_format": "detailed"})
        p1 = _payload(r1)
        print("ask is_error:", r1.is_error, "|", json.dumps(p1, ensure_ascii=False)[:300])
        if follow_up and not r1.is_error:
            r2 = await s.call_tool("ian_ask", {"provider": provider, "prompt": follow_up,
                                               "conversation_id": p1["conversation_id"]})
            print("continue:", json.dumps(_payload(r2), ensure_ascii=False)[:200])
        bad = await s.call_tool("ian_ask", {"provider": "nope", "prompt": "x"})
        print("bad provider is_error:", bad.is_error, "|", bad.content[0].text[:160])
        conv = _payload(await s.call_tool("ian_conversations", {}))
        print("conversations:", [(c["conversation_id"][:18], c["turns"])
                                 for c in conv["conversations"]])


if __name__ == "__main__":
    args = sys.argv[1:]
    follow = args[args.index("--continue") + 1] if "--continue" in args else None
    asyncio.run(main(args[0], args[1], follow))
