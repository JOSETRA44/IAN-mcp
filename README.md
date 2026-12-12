<img width="1600" height="500" alt="IAN MCP" src="https://github.com/user-attachments/assets/6cc212c2-c756-4f5c-b70a-451dc93d35d4" />

# IAN — use your ChatGPT, Gemini and Claude.ai web sessions as MCP tools

<!-- mcp-name: io.github.JOSETRA44/ian-mcp -->

[![CI](https://github.com/JOSETRA44/IAN-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/JOSETRA44/IAN-mcp/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/ian-mcp)](https://pypi.org/project/ian-mcp/)
[![Python](https://img.shields.io/pypi/pyversions/ian-mcp)](https://pypi.org/project/ian-mcp/)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue)](https://github.com/JOSETRA44/IAN-mcp/blob/main/LICENSE)

IAN is an MCP server and command-line tool. It lets terminal AI agents (Claude Code,
Codex, Gemini CLI, OpenCode or any other MCP client) ask ChatGPT, Gemini and Claude.ai
through **your own logged-in web accounts**. No API keys: usage counts against your web
plan.

Created and maintained by **José Gabriel Huanaco Muñoz**
([@JOSETRA44](https://github.com/JOSETRA44)). MIT licence.

- **HTTP-first, browser on demand.** You sign in once in a dedicated browser window that
  closes itself; afterwards IAN talks to the service over HTTP. A browser is relaunched
  (headless, for seconds) only when HTTP cannot renew the session. Why this is possible —
  and where it is not — is measured in
  [`docs/research/2026-11-05-session-evidence.md`](https://github.com/JOSETRA44/IAN-mcp/blob/main/docs/research/2026-11-05-session-evidence.md).
- **Your credentials stay yours.** Sessions are encrypted at rest (key in the OS keyring),
  never logged, never put in file names, and IAN never touches your everyday browser.
- **Scales to many providers.** Each web AI is a plugin discovered through Python entry
  points ([adding a provider](https://github.com/JOSETRA44/IAN-mcp/blob/main/docs/providers/adding-a-provider.md)).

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

## Install

Requires Python 3.12+ (tested on 3.12–3.14, Windows and Linux; macOS in CI) and, for
signing in, Chrome, Edge, Chromium or Brave.

> **Not on PyPI yet.** Until the first release, install from GitHub with
> `uv tool install git+https://github.com/JOSETRA44/IAN-mcp`, then continue from
> `ian doctor` below. The `uvx ian-mcp` forms work once the package is published.

```bash
uv tool install ian-mcp        # or: pipx install ian-mcp   ·   pip install ian-mcp
ian doctor                     # checks this machine and tells you what is missing
ian login gemini               # one-time per AI (chatgpt, claude): you sign in yourself
ian install claude             # registers the MCP server in Claude Code (also: codex, gemini, opencode)
```

Any MCP client can also start the server directly with **`uvx ian-mcp`** (stdio). For
clients configured with JSON (Claude Desktop, Cursor, VS Code…):

```json
{ "mcpServers": { "ian": { "command": "uvx", "args": ["ian-mcp"] } } }
```

From source: `git clone https://github.com/JOSETRA44/IAN-mcp && cd IAN-mcp && uv sync &&
uv run ian doctor`.

## Use

```bash
ian login gemini                      # one-time; a dedicated Chrome window opens
ian catalog chatgpt                   # live models, reasoning, tools, GPTs, projects
ian ask gemini "Explain DBSC in one sentence" -m "3.1 Pro"
ian ask gemini "Now in Spanish" -c gemini:c_...   # continue a conversation
ian ask claude "Latest Python release?" -t web_search --json   # see "applied"
ian ask chatgpt "Describe this" -f photo.png -a g-gFt1ghYJl     # file + a GPT
ian consult -p gemini -p claude -p chatgpt "Review this idea: ..."
ian jobs                              # background jobs started from MCP
ian jobs job_... --cancel             # stop one (e.g. a deep research you no longer need)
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
devil's advocate…), watch them run with live timers, compare them in a table (reported
model, duration, words, tools) and side by side, see what an answer changed after a
cross-review (`±` diff), ask for a synthesis, and continue any line of work later.

- **Tareas** — tasks, retry/regenerate one answer, archive/restore/delete, verdicts
  (★ preferred · ✓ useful · ✗ wrong).
- **Valorar** — unrated answers one at a time: `1`/`2`/`3`, `S` skip, `←`/`→`, `O` open.
- **Observabilidad** — measured latency (p50/p95) per AI and model, success, errors with
  their message, tools, health and protective pauses, human verdicts, recent turns.
- `Ctrl/⌘+K` command menu for every action and task; `?` lists the shortcuts; works on
  mobile (drawer navigation).

Task work runs in detached `ian worker` processes, so closing the browser, `ian ui` or the
agent does not stop it. Workspaces are shared with MCP (`ian_task`) and the CLI
(`ian tasks`); every turn is traced (`ui|mcp|cli`, purpose, task/assignment).
Design and evidence: `docs/research/2026-11-06-collaboration-platform.md`,
`docs/research/2026-11-06-platform-maturity.md`.

### Metrics
```bash
ian metrics                 # per AI/model: health, n, success, p50, p95, errors (24 h)
ian metrics --hours 168 --json
ian metrics --prune-days 90 # drop old turn records (turns of existing tasks are kept)
```
Every number comes from the turn log; p95 needs ≥ 5 samples; cached answers are counted
apart. After a rate limit IAN pauses sends to that AI for 10 min to protect the account
(`fresh=true` overrides), and says so instead of failing later.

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
| `ian_job` | status / result / cancel of background asks (deep research is always background); long results are clipped like `ian_ask`'s (`truncated`, `response_format="detailed"` for up to 60k chars) and cache hits say `cached_at` |
| `ian_task` | the same persistent multi-AI tasks the web UI shows: create (several approaches), run, rerun one, status, continue, review, synthesize, judge (record which answer the agent used) |
| `ian_context` | search the user's past chats across providers (read-only) → ranked, budgeted snippets with provenance; or relevant excerpts of one chat; no arguments → IAN's recent threads |
| `ian_consult` | independent (blind, neutral, structured) opinions; `mode="debate"` adds an anonymised critique round |
| `ian_providers` | capabilities + login state + 24 h health measured from real turns (ok/degraded/down/unknown, p50/p95 s, success rate, `paused_for_s` during a protective pause); `check_sessions` probes live |

Agent guidance (when to continue a thread vs. quote context, how to avoid flattering
answers, how to keep context small) ships as a skill: `ian install skill --apply` copies
[`src/ian/skills/ian/SKILL.md`](https://github.com/JOSETRA44/IAN-mcp/blob/main/src/ian/skills/ian/SKILL.md) (shipped inside the package) to `~/.claude/skills/ian`.

Errors come back as `is_error` with a `code` and an actionable `hint` (e.g.
`not_logged_in` → "ask the user to run `ian login gemini`"). Task/workspace ids IAN does not
know are `not_found`, wrong arguments `bad_request`, and an action asked for too early (still
running, nothing finished yet) `not_ready`.

## Architecture (Clean Architecture)
```
src/ian/
  domain/          entities, capability matrix, typed errors — no I/O
  application/     ports, use cases (IanService), recovery policy, provider registry
  application/     … metrics (from the turn log), tasks + work orders, jobs, context,
                   deliberation, policies (recovery, rate-limit cool-down)
  infrastructure/  encrypted vault + cross-process lock, sqlite (conversations, jobs,
                   tasks, turn log, answer cache), detached workers, CDP browser, paths
  providers/       _sdk/ (WebSession, PageTransport + with_page_fallback, ephemeral_page),
                   gemini/ claude/ chatgpt/ (protocol.py pure + adapter), google/, fake/
  interfaces/      cli.py (typer), mcp_server.py (MCP SDK v2), web/ (Starlette + static UI)
  container.py     composition root
```
Decisions: [ADR-0001 Python](https://github.com/JOSETRA44/IAN-mcp/blob/main/docs/adr/0001-python.md) ·
[ADR-0002 transport ladder](https://github.com/JOSETRA44/IAN-mcp/blob/main/docs/adr/0002-transport-ladder.md) ·
[ADR-0003 session ownership](https://github.com/JOSETRA44/IAN-mcp/blob/main/docs/adr/0003-session-ownership.md)

## Configuration
```bash
ian doctor                         # checks this machine; every problem comes with a fix
ian config show                    # effective settings and their source (env > file > default)
ian config set chrome /usr/bin/chromium
ian config set cache_ttl_s 0       # disable the answer cache
```
Settings live in `<IAN_HOME>/config.toml` (`[ian]` table). Environment variables override
the file, so containers and CI can still set anything:

| Var | Purpose |
|---|---|
| `IAN_HOME` | state dir (vault, profiles, sqlite, artifacts); default `~/.ian` |
| `IAN_TIMEZONE` | IANA zone sent to Claude.ai; default: the system zone |
| `IAN_VAULT_KEY` | base64 AES key instead of the OS keyring (CI/headless) |
| `IAN_CHROME` | browser executable for login/mint |
| `IAN_DISABLE_MINT=1` | never relaunch a browser automatically (Workspace accounts) |
| `IAN_ENABLE_FAKE=1` | enable the offline `fake` provider |
| `IAN_CACHE_TTL_S` | answer-cache lifetime for identical plain questions; default 21600, `0` disables |
| `IAN_TASKS_INPROCESS=1` | run task/job work in the calling process instead of detached workers |

## Development
```bash
uv sync --locked
uv run pytest -q                 # offline suite
uv run ruff check src tests tools && uv run pyright
uv run python tools/e2e_mcp.py fake "hola" --continue "otra"   # MCP over stdio
uv run python tools/ui_check.py   # drives the web UI with real keyboard/mouse (isolated home)
uv run python tools/measure_mcp_cost.py --live   # tokens the MCP tools cost an agent
uv run python tools/eval_agents.py --tasks context-cache --repeat 5   # A/B with vs without IAN
```
`eval_agents.py` runs the same agent CLI with and without IAN (isolated: no shell, `~/.ian`
unreadable), records time/tokens/cost/tool calls, and has a blind judge score each pair
against a rubric. It spends the agent's plan (and web-AI quota for IAN runs).

## Security

How sessions are stored and how to report a vulnerability:
[SECURITY.md](https://github.com/JOSETRA44/IAN-mcp/blob/main/SECURITY.md). Sessions are
encrypted at rest, vault files are named by hash, credential-looking values are redacted
from errors and tool output, and `ian ui` only answers requests addressed to loopback.

## Author

IAN is written by José Gabriel Huanaco Muñoz ([@JOSETRA44](https://github.com/JOSETRA44)).
Issues and pull requests are welcome: [CONTRIBUTING.md](https://github.com/JOSETRA44/IAN-mcp/blob/main/CONTRIBUTING.md).

> Unofficial. Uses your personal web sessions; automated use may conflict with a service's
> terms and can get an account rate-limited or flagged. Keep volumes human-scale.
