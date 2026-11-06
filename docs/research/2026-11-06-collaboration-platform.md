# Collaboration platform v1: workspaces, multi-AI tasks, web UI (2026-11-06)

## 0. Investigation first: the two "Comparar SQLite PostgreSQL" chats
Cross-checked ChatGPT's own record with IAN's local index:

| ChatGPT conversation | Created | User turns | Explanation |
|---|---|---|---|
| `6aede4f6…` | 14:32:23 | 1 (round 1) | first `tools/e2e_context.py` run; round 2 failed (continuation bug, fixed) |
| `6aede57e…` | 14:34:39 | 2 (round 1 + round 2, same thread) | re-run after the fix |

Legitimate runs, not a duplication: same title because ChatGPT titles from the same prompt.
Gap revealed: nothing in IAN tied a conversation to "deliberation run X, round N".
**Fix:** every turn now records a `Trace` (origin ui|mcp|cli, purpose, task/assignment,
run id) in a `turns` table with a prompt digest; deliberations get one `run_id` per run
and purposes `deliberation:round1/2`. Two rows with the same digest and purpose = a real
duplicate; the web UI shows this table per task.

## 1. Critique and decisions
- **Consulting models ≠ delegating to agents.** Both fit the same port: a CLI agent (Codex,
  Claude Code via Jaravi) can later be a `ProviderAdapter` ("ask → result"), so tasks can mix
  web AIs and agents without new infrastructure. Not built now (no evidence of need yet).
- **Not "three chat windows":** the unit is a *Task* (neutral brief) with *Assignments* (one
  AI + one approach, own persistent conversation) and task-level tools: cross-review,
  synthesis, continue, duplicate, trace, context from past chats.
- **One application layer, three interfaces:** `application/tasks.TaskService` holds all task
  logic. `interfaces/web` (Starlette, JSON + static), MCP `ian_task`, CLI `ian tasks`/`ian ui`
  are thin. Workspaces live in the same SQLite → shared between UI, MCP and CLI.
- **No over-engineering:** no SPA framework or build step, no WebSockets (2.5 s polling while
  running), in-process execution with pid tracking (`interrupted` when the process died).

## 2. Architecture
```
domain        Workspace, Task(status derived), Assignment(history), Trace, TurnRecord
application   TaskService (create/run/continue/cross_review/synthesize/wait/trace)
              ports: WorkspaceRepo, TurnLog;  IanService records every turn's Trace
infrastructure SqliteWorkspaceRepo (workspaces, tasks, assignments, turns)
interfaces    web/app.py + web/static (UI)  ·  mcp_server.ian_task  ·  cli ui|tasks
```
Security: loopback only; per-process token injected in the page and required on /api;
artifacts served only from ~/.ian/artifacts (path traversal test).

## 3. Visual system (from styles.txt)
Tokens kept: `--blue #0e2ac5` and its orb gradient for primary actions/running state, ink
`#0a0a0a/#1a1a1a`, greys `#454957/#737987/#9297a4`, background `#f7fafc` + radial
`#fff→#ecefff→#c2d1ff`, glass surfaces (white alpha + blur + inset highlight + gradient
border), Raleway headings, Inter body, JetBrains Mono uppercase labels, Space Grotesk
wordmark, 999px pills, black selected state, ease `cubic-bezier(.16,1,.3,1)`, reduced-motion.
Dropped (landing-page devices unsuited to a work tool): hero, WebGL, marquee, loader.

## 4. Live validation (real accounts)
| Flow | Result |
|---|---|
| Task with Gemini (critic), Claude.ai (implementer), ChatGPT (devil's advocate) via the UI API | done in 20 s; 3 trace rows, 3 independent conversations |
| Synthesis by Claude.ai | done in ~20 s, labelled by approach |
| Continue Claude.ai's assignment | turn 2 in the same conversation (`history: run → continue`) |
| Same task from an MCP client in another process | `ian_task(status)` → done, synthesis done |
| UI screenshots (1440×1000) | composer + task view render with the design system |

Finding → fix: with the first approach prompt ChatGPT as *devil's advocate* recommended the
same cache-aside as everyone. The prompt now states that diversity of angles is the point
and asks each AI to commit to its approach; re-run: "No implementaría Redis ni una caché
distribuida de entrada… primero medir p95/p99…" (measurable change).
Also: synthesis/review prompts now ask to answer in the task's language (headings came
back in English).

## 5. Next (only after use shows the need)
Agents as providers (Jaravi), task templates, per-assignment cost/quota display, export.
