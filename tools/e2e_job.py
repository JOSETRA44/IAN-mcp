"""E2E: start a background ian_ask over MCP stdio and poll ian_job until it finishes.

Usage: uv run python tools/e2e_job.py <provider> "<prompt>" [tool ...]
"""

import asyncio
import json
import os
import sys
import time

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


async def main(provider: str, prompt: str, tools: list[str]) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "ian", "mcp"],
                                   env=dict(os.environ))
    async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
        await s.initialize()
        t0 = time.monotonic()
        r = await s.call_tool("ian_ask", {"provider": provider, "prompt": prompt,
                                          "tools": tools, "background": True})
        start = r.structured_content or {}
        print("started:", start, flush=True)
        job_id = start.get("job_id")
        while job_id and time.monotonic() - t0 < 50 * 60:
            await asyncio.sleep(30)
            st = (await s.call_tool("ian_job", {"job_id": job_id})).structured_content or {}
            print(f"{time.monotonic() - t0:6.0f}s status={st.get('status')}", flush=True)
            if st.get("status") not in ("running",):
                res = st.get("result") or {}
                print(json.dumps({"status": st.get("status"), "error": st.get("error"),
                                  "applied": res.get("applied"), "model": res.get("model"),
                                  "url": res.get("url"),
                                  "text_head": (res.get("text") or "")[:700],
                                  "text_len": len(res.get("text") or "")},
                                 ensure_ascii=False, indent=1))
                break


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3:]))
