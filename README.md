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

## Status (2026-11-06) — every ✅ was verified live on real accounts

| | chat / threads | model choice | reasoning | web search | images | files | deep research | assistants / projects |
|---|---|---|---|---|---|---|---|---|
| **Gemini** | ✅ | ✅ (per-account header, confirmed by the reply) | — | — | ✅ generate + download | ✅ upload | ⛔ not wired | ⛔ Gems not wired |
| **Claude.ai** | ✅ | ✅ | requested; thinking block reported when seen | ✅ | — | ✅ text inline, images/PDF upload | ⛔ | project id accepted (untested: 0 projects) |
| **ChatGPT** | ✅ | ✅ `?model=` | via model variants (`-thinking`/`-instant`) | ✅ | ✅ generate + input | ✅ | 🧪 starts the Deep Research App; its report stays in ChatGPT's panel | ✅ GPTs (`g-…`), projects |

Every answer carries `applied`: what the **service itself** reported it used (model slug,
search calls, thinking blocks, files, GPT id) — never an echo of the request. Options a
provider cannot honour are rejected with a clear error, never silently ignored.

Transport per provider: Gemini HTTP (+ headless `mint` to revive a session); Claude.ai HTTP,
or from inside the real page when Cloudflare asks for a browser; ChatGPT HTTP for everything
except the moment of sending (its own UI in a ~6-8 s off-screen browser). IAN never forges
anti-bot tokens nor replays clearance cookies. Evidence: `docs/research/`.

| Not yet | Why |
|---|---|
| Grok, MS Copilot | reported to need browser-only anti-bot tokens (not investigated live) |
| NotebookLM, DeepSeek, Qwen, Perplexity | next providers; research in docs/research |

Login: `ian login <provider>` (Gemini: DevTools-launched dedicated profile; Claude.ai and
ChatGPT: a completely normal browser window, session read afterwards). You sign in yourself.

`ian providers` prints the live capability matrix.

## Install & use

```bash
uv tool install --from . ian-mcp      # or: uv sync && uv run ian ...
ian login gemini                      # one-time; a dedicated Chrome window opens
ian catalog chatgpt                   # live models, reasoning, tools, GPTs, projects
ian ask gemini "Explain DBSC in one sentence" -m "3.1 Pro"
ian ask gemini "Now in Spanish" -c gemini:c_...   # continue a conversation
ian ask claude "Latest Python release?" -t web_search --json   # see "applied"
ian ask chatgpt "Describe this" -f photo.png -a g-gFt1ghYJl     # file + a GPT
ian consult -p gemini -p claude -p chatgpt "Review this idea: ..."
ian jobs                              # background jobs started from MCP
ian status                            # probe stored sessions
```

Import instead of opening a browser (e.g. a Firefox cookie export, which is not
device-bound): `ian login gemini --import cookies.json`. If another browser keeps using that
session, add `--borrowed` so IAN never rotates it (rotation would log that browser out).

### Web workspace (humans + agents on the same tasks)
```bash
ian ui          # http://127.0.0.1:8765 — workspaces, multi-AI tasks, compare, continue
```
Create a task once, send it to several AIs with different approaches (critic, implementer,
devil's advocate…), watch them run, compare side by side, ask for a cross-review or a
synthesis, and continue any line of work later. Workspaces are shared with MCP
(`ian_task`) and the CLI (`ian tasks`); every turn is traced (`ui|mcp|cli`, purpose,
task/assignment). Design and validation: `docs/research/2026-11-06-collaboration-platform.md`.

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
| `ian_ask` | prompt a web AI with `model`, `reasoning`, `tools` (web_search, deep_research, image_generation), `assistant`, `project`, `files`; continue with `conversation_id`; `background` → job; identical plain questions are served from a 6 h cache (`cached_at`), `fresh=true` resends |
| `ian_catalog` | the account's live models (+ reasoning levels and tools each accepts), plan, assistants, projects — compact by default, `detailed=true` for labels/notes/everything |
| `ian_job` | status / result / cancel of background asks (deep research is always background) |
| `ian_task` | the same persistent multi-AI tasks the web UI shows: create (several approaches), run, status, continue, review, synthesize |
| `ian_context` | search the user's past chats across providers (read-only) → ranked, budgeted snippets with provenance; or relevant excerpts of one chat; no arguments → IAN's recent threads |
| `ian_consult` | independent (blind, neutral, structured) opinions; `mode="debate"` adds an anonymised critique round |
| `ian_providers` | capabilities + login state + 24 h health measured from real turns (ok/degraded/down/unknown, p50/p95 s, success rate); `check_sessions` probes live |

Agent guidance (when to continue a thread vs. quote context, how to avoid flattering
answers, how to keep context small) ships as a skill: `ian install skill --apply` copies
[`skills/ian/SKILL.md`](skills/ian/SKILL.md) to `~/.claude/skills/ian`.

Errors come back as `is_error` with a `code` and an actionable `hint` (e.g.
`not_logged_in` → "ask the user to run `ian login gemini`").

## Architecture (Clean Architecture)
```
src/ian/
  domain/          entities, capability matrix, typed errors — no I/O
  application/     ports, use cases (IanService), recovery policy, provider registry
  infrastructure/  encrypted vault + cross-process lock, sqlite (conversations, jobs),
                   CDP browser (login / mint), paths (~/.ian)
  providers/       _sdk/ (WebSession, PageTransport + with_page_fallback, ephemeral_page),
                   gemini/ claude/ chatgpt/ (protocol.py pure + adapter), google/, fake/
  interfaces/      cli.py (typer), mcp_server.py (MCP SDK v2)
  container.py     composition root
```
Decisions: [ADR-0001 Python](docs/adr/0001-python.md) ·
[ADR-0002 transport ladder](docs/adr/0002-transport-ladder.md) ·
[ADR-0003 session ownership](docs/adr/0003-session-ownership.md)

## Environment
| Var | Purpose |
|---|---|
| `IAN_HOME` | state dir (vault, profiles, sqlite, artifacts); default `~/.ian` |
| `IAN_TIMEZONE` | IANA zone sent to Claude.ai; default: the system zone |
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
