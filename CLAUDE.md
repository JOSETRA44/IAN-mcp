# CLAUDE.md — IAN

Web-AI sessions (Gemini, ChatGPT, Claude.ai, …) as MCP/CLI tools. Read
[README.md](README.md), then the evidence in
[docs/research/2026-11-05-session-evidence.md](docs/research/2026-11-05-session-evidence.md)
before changing anything about auth.

## Rules that are not obvious from the code
1. **Never rotate or mint a `borrowed` session.** Rotating a Google cookie invalidates the
   other holder's copy — that is exactly how the predecessor project logged users' Chrome out.
2. **Every turn holds the cross-process account lock and re-reads credentials inside it.**
   Each agent spawns its own `ian mcp`; two processes rotating one account log each other out.
3. **Classify by type, never by provider wording.** Raise `ian.domain.errors.*` with a hint.
   Phrase-matching Gemini's quota text broke silently when Google reworded it.
4. **Wire formats live in pure `protocol.py` modules** with offline tests; field positions
   are Google/OpenAI-internal and drift. Unknown shapes → `ProtocolDrift`, not IndexError.
5. **Set the fewest payload slots possible.** The predecessor hand-built a 69-slot Gemini
   payload that silently stopped generating when the web app moved to 81 slots.
6. **No credential values in logs, exceptions, paths or test output.** Vault file names are
   hashes. Pass agent-facing text through `redact()`.
7. **Browser = dedicated IAN profile, short-lived.** Never the user's everyday profile;
   no stealth patches, no password storage, no captcha solving.
8. **MCP SDK is v2** (`mcp.server.mcpserver.MCPServer`, not FastMCP). Non-`ToolError`
   exceptions reach the model as a bare "Error executing tool" — convert `IanError`.
9. AGPL references (gemini_webapi) = knowledge only; do not copy code.

## Commands
```bash
uv run pytest -q ; uv run ruff check src tests tools ; uv run pyright
uv run python tools/probe_gemini_borrowed.py         # live, borrowed jar, read-only
uv run python tools/e2e_mcp.py gemini "hola" --continue "y?"   # needs IAN_HOME w/ login
```
