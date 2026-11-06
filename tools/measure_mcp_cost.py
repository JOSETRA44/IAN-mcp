"""Measure what IAN costs an agent's context window, from the real MCP server.

- schema cost: the tools/list payload every agent session loads (instructions + tools);
- result cost: size of typical tool results (ian_providers, ian_catalog, ian_context).
Tokens are estimated as chars/4 (rough, consistent across runs — use it for deltas).
Usage: uv run python tools/measure_mcp_cost.py [--live]
"""

import asyncio
import json
import os
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def tok(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False)) // 4


async def main(live: bool) -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "ian", "mcp"],
                                   env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        init = await s.initialize()
        tools = (await s.list_tools()).tools
        instr = init.instructions or ""
        rows = sorted(((t.name, tok({"name": t.name, "description": t.description,
                                     "inputSchema": t.input_schema,
                                     "outputSchema": t.output_schema})) for t in tools),
                      key=lambda x: -x[1])
        total = sum(n for _, n in rows) + len(instr) // 4
        print(f"schema cost ≈ {total} tokens  (instructions {len(instr) // 4}, "
              f"{len(tools)} tools)")
        for name, n in rows:
            print(f"   {name:18} {n:5}")
        if live:
            for name, args in (("ian_providers", {}), ("ian_catalog", {"provider": "chatgpt"}),
                               ("ian_context", {"query": "estrategia de caché API",
                                                "max_chars": 1500})):
                res = await s.call_tool(name, args)
                print(f"result {name:14} ≈ {tok(res.structured_content)} tokens")


if __name__ == "__main__":
    asyncio.run(main("--live" in sys.argv))
