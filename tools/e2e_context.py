"""E2E over MCP stdio: context discovery, cross-provider context injection, deliberation."""

import asyncio
import json
import os
import sys
import time

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client


def size(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False))


async def main() -> None:
    params = StdioServerParameters(command=sys.executable, args=["-m", "ian", "mcp"],
                                   env=dict(os.environ))
    async with stdio_client(params) as (r, w), ClientSession(r, w) as s:
        await s.initialize()
        t = time.monotonic()
        a = (await s.call_tool("ian_context", {"query": "Model Context Protocol MCP clientes",
                                               "max_chars": 1200})).structured_content
        print(f"A context: {time.monotonic() - t:.1f}s, {size(a)} chars returned")
        for h in a["results"]:
            print("   ", h["conversation_id"][:22], h["origin"], h["title"][:40])
        src = next(h["conversation_id"] for h in a["results"]
                   if h["provider"] == "chatgpt" and h["origin"] == "ian")
        t = time.monotonic()
        b = (await s.call_tool("ian_ask", {
            "provider": "claude", "context_from": [src], "model": "claude-haiku-5-5",
            "prompt": "Según el contexto citado, ¿cuándo y quién presentó MCP? Una frase, y "
                      "di de qué fuente lo sacas."})).structured_content
        print(f"B inject chatgpt->claude: {time.monotonic() - t:.1f}s |", b["text"][:220])
        t = time.monotonic()
        c = (await s.call_tool("ian_consult", {
            "providers": ["gemini", "claude", "chatgpt"], "mode": "debate", "max_words": 90,
            "prompt": "Para una aplicación de escritorio de un solo usuario que guarda unos "
                      "pocos miles de registros, ¿conviene SQLite o PostgreSQL?"})
             ).structured_content
        print(f"C debate: {time.monotonic() - t:.1f}s, {size(c)} chars returned | summary:",
              c["summary"])
        for p in c["positions"]:
            ini, fin = p.get("initial", {}), p.get("final") or {}
            err = (p.get("error") or fin.get("error") or {}).get("code")
            print(f"   {p['provider']:8} R1: {str(ini.get('answer'))[:60]!r} "
                  f"conf={ini.get('confidence')} | R2: {str(fin.get('answer'))[:50]!r} "
                  f"conf={fin.get('confidence')} revised={fin.get('revised')} err={err}")


if __name__ == "__main__":
    asyncio.run(main())
