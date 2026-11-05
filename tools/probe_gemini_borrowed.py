"""Live probe: Gemini adapter with a BORROWED jar (read from notebooklm-mcp-cli).

owner="borrowed" => IAN never rotates these cookies and nothing is written back, so the
other tool's session is not disturbed. Prints only non-secret facts.
Run: uv run python tools/probe_gemini_borrowed.py
"""

import asyncio
import json
import time
from datetime import UTC, datetime
from pathlib import Path

from ian.domain.models import AskRequest, Conversation, Credentials
from ian.providers.gemini import GeminiAdapter

NLM_AUTH = Path.home() / ".notebooklm-mcp-cli" / "auth.json"


async def main() -> None:
    jar = json.loads(NLM_AUTH.read_text())["cookies"]
    creds = Credentials("gemini", "probe", cookies=jar, owner="borrowed", minted_by="nlm-cdp")
    g = GeminiAdapter()

    t = time.time()
    r1, st = await g.ask(AskRequest("gemini", "Recuerda el número 4817. Responde solo: OK"),
                         creds, None)
    print(f"turn1 {time.time() - t:.1f}s | {r1.text[:60]!r} | {r1.conversation_id[:12]}")

    now = datetime.now(UTC)
    conv = Conversation(r1.conversation_id, "gemini", "probe", "p", st, now, now)
    t = time.time()
    r2, st2 = await g.ask(
        AskRequest("gemini", "¿Qué número te pedí recordar? Responde solo el número."),
        creds, conv)
    print(f"turn2 {time.time() - t:.1f}s | {r2.text[:60]!r} | same cid: {st2['cid'] == st['cid']}")


if __name__ == "__main__":
    asyncio.run(main())
