# IAN — web AI sessions as tools for terminal agents

IAN lets Claude Code, Codex, OpenCode, Gemini CLI and any MCP client use **your own
logged-in web accounts** of Gemini, ChatGPT, Claude.ai and other web AIs as tools —
no API keys; usage counts against your web plan.

- **HTTP-first, browser on demand.** You sign in once in a dedicated browser window that
  closes itself; afterwards IAN talks to the service over HTTP. A browser is relaunched
  (headless, for seconds) only when HTTP cannot renew the session. Why this is possible —
  and where it is not — is measured in
  [`docs/research/2026-11-05-session-evidence.md`](docs/research/2026-11-05-session-evidence.md).
- **Your credentials stay yours.** Sessions are encrypted at rest (key in the OS keyring),
  never logged, never put in file names, and IAN never touches your everyday browser.
- **Scales to many providers.** Each web AI is a plugin discovered through Python entry
  points ([adding a provider](docs/providers/adding-a-provider.md)).

## Status (2026-11-05)

| Provider | chat | conversation | images | files | notes |
|---|---|---|---|---|---|
| Gemini | ✅ verified | ✅ verified | 🧪 URLs only | planned | fresh `ian login` + HTTP-only use verified; lifetime soak running |
| Claude.ai | ✅ verified | ✅ verified | — | planned | `login_mode=plain` (normal browser, session read afterwards); ~1.5–3.7 s/turn |
| ChatGPT | ✅ verified | ✅ verified | ✅ generate + input | ✅ images | HTTP for session/reads/downloads; the site's own UI sends in a ~6-8 s off-screen browser, closed before the answer ([evidence](docs/research/2026-11-05-chatgpt-http.md)) |
| Grok, MS Copilot | not investigated live | | | | reported to need browser-only anti-bot tokens |
| NotebookLM, DeepSeek, Qwen, Perplexity | planned | | | | evidence in docs/research |

Login: `ian login <provider>` opens a dedicated Chrome profile with the launch configuration
Google accepts (see [docs/research/2026-11-05-login-rejection.md](docs/research/2026-11-05-login-rejection.md));
you sign in yourself, the window closes, and IAN continues over HTTP.

`ian providers` prints the live capability matrix.

## Install & use

```bash
uv tool install --from . ian-mcp      # or: uv sync && uv run ian ...
ian login gemini                      # one-time; a dedicated Chrome window opens
ian ask gemini "Explain DBSC in one sentence"
ian ask gemini "Now in Spanish" -c gemini:c_...   # continue a conversation
ian consult -p gemini -p chatgpt "Review this idea: ..."
ian status                            # probe stored sessions
```

Import instead of opening a browser (e.g. a Firefox cookie export, which is not
device-bound): `ian login gemini --import cookies.json`. If another browser keeps using that
session, add `--borrowed` so IAN never rotates it (rotation would log that browser out).

### Register with your agent
```bash
ian install claude     # prints: claude mcp add -s user ian -- <ian> mcp   (--apply to run)
ian install codex
ian install gemini
ian install opencode   # prints the JSON block for opencode.json
```

### MCP tools
| Tool | Purpose |
|---|---|
| `ian_ask` | prompt a web AI; continue with `conversation_id`; `response_format` concise/detailed |
| `ian_consult` | same prompt to several web AIs in parallel (second opinions) |
| `ian_providers` | capability matrix + login state (`check_sessions` to probe live) |
| `ian_conversations` | recent threads to continue |

Errors come back as `is_error` with a `code` and an actionable `hint` (e.g.
`not_logged_in` → "ask the user to run `ian login gemini`").

## Architecture (Clean Architecture)
```
src/ian/
  domain/          entities, capability matrix, typed errors — no I/O
  application/     ports, use cases (IanService), recovery policy, provider registry
  infrastructure/  encrypted vault + cross-process lock, sqlite index, CDP browser (login/mint)
  providers/       gemini/ (protocol.py pure + adapter), google/ (shared session), fake/
  interfaces/      cli.py (typer), mcp_server.py (MCP SDK v2)
  container.py     composition root
```
Decisions: [ADR-0001 Python](docs/adr/0001-python.md) ·
[ADR-0002 transport ladder](docs/adr/0002-transport-ladder.md) ·
[ADR-0003 session ownership](docs/adr/0003-session-ownership.md)

## Environment
| Var | Purpose |
|---|---|
| `IAN_HOME` | state dir (vault, profiles, sqlite); default: user data dir |
| `IAN_VAULT_KEY` | base64 AES key instead of the OS keyring (CI/headless) |
| `IAN_CHROME` | browser executable for login/mint |
| `IAN_DISABLE_MINT=1` | never relaunch a browser automatically (Workspace accounts) |
| `IAN_ENABLE_FAKE=1` | enable the offline `fake` provider |

## Development
```bash
uv sync
uv run pytest -q                 # offline suite
uv run ruff check src tests && uv run pyright
uv run python tools/e2e_mcp.py fake "hola" --continue "otra"   # MCP over stdio
```

> Unofficial. Uses your personal web sessions; automated use may conflict with a service's
> terms and can get an account rate-limited or flagged. Keep volumes human-scale.
