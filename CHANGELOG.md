# Changelog

All notable changes. Versions follow [SemVer](https://semver.org/); dates are UTC.

## 0.2.0

### Added
- Observability from real turns: `ian metrics`, `/api/metrics`, *Observabilidad* view,
  per-provider health in `ian_providers` (p50/p95, success, errors with messages,
  recency-aware health, protective pause).
- Web UI as a product: sections (Tareas · Valorar · Observabilidad), `Ctrl/⌘+K` command
  menu, comparison table, per-answer retry/regenerate, verdicts and a rating queue,
  version diff (`±`), archive/restore/delete, first-run checklist, mobile drawer,
  WCAG AA text contrast, `?` shortcuts guide.
- Answer cache for identical plain questions (`fresh=true` bypasses).
- Detached `ian worker` processes: tasks and background jobs survive the UI or agent.
- Account protection: typed rate-limit errors, backoff, 10-minute send pause.
- `ian doctor`, `ian config show|set` (`<IAN_HOME>/config.toml`), `ian-mcp` executable
  (`uvx ian-mcp`), MCP Registry manifest (`server.json`).
- Evaluation harness `tools/eval_agents.py` (isolated A/B with blind judge),
  `tools/ui_check.py` (real keyboard/mouse UI checks), `tools/smoke_installed.py`.
- `ian jobs <job_id> --cancel` stops a background job from the terminal.

### Fixed
- ChatGPT: tool `@mention` prefix broke send registration; new image requests landed
  in an old thread (the menu's image entry navigates to an existing conversation).
- MCP turns recorded as `cli`; provider-internal tool ids in metrics.
- Installed packages: `ian install skill` (skill now shipped in the package), durable MCP
  command under `uvx`/`pipx`, browser detection on Linux/macOS, `mcp>=2.3` requirement.
- Vault: a key file created without an OS keyring was ignored once a keyring appeared,
  and a process without keyring access minted a new key file; either way every stored
  session became undecryptable. The key is now chosen by opening an existing entry, a new
  key is only created for an empty vault, and failures are the typed `vault_unreadable`.
- Account lock: a held lock is refreshed while in use, so a long turn (deep research) is
  no longer taken over by another IAN process after 6 minutes.
- Web UI: requests whose `Host` is not loopback are refused (DNS rebinding could read the
  API token from the page).
- CLI: tracebacks never print local variables (Typer < 0.23 printed cookie values on a
  bad `ian login --import` file); malformed cookie exports and unknown providers give a
  clean, typed message.
- Redaction now happens in `IanError.to_dict()`, covering job/task records and consult
  answers; bare JWTs (ChatGPT access token) are redacted too.
- Wire-format parsers raise `protocol_drift` on unexpected shapes instead of raw
  `TypeError`/`KeyError` (a bare "Error executing tool" for agents).
- Packaging: `ian.__version__` and the MCP server's announced version come from the
  package metadata (were 0.1.0 / hard-coded); `uv.lock` matches 0.2.0; `typer>=0.15.4`
  (earlier 0.15.x crash with current click).
- Background jobs started from MCP were recorded as `cli` turns once a worker ran them
  (the work order dropped the trace), skewing `ian metrics` and the turn log.
- A worker that died before writing its result (OOM, `kill -9`) stayed a zombie child of
  the MCP/UI process, so its job read `running` forever instead of `interrupted`. Exited
  child workers are now reaped when their liveness is checked (POSIX).
- With `IAN_TASKS_INPROCESS=1`, cancelling a job from another process sent SIGTERM to the
  process that started it — another agent's `ian mcp` or the web UI. Only dedicated
  `ian worker` processes are signalled now (new `worker` column in the jobs table, added
  automatically to existing databases).
- `ian_job` returned results whole (a deep research report could flood the agent's
  context); it now clips like `ian_ask`, accepts `response_format` and reports `cached_at`
  when the answer came from the cache.
- Task errors carried misleading codes and no hint: a missing task or a bad verdict came
  back as `conversation_not_found`, an empty assignment list as `unknown_provider`. New
  typed errors `not_found`, `bad_request` and `not_ready`, each with a hint.
- The offline `fake` provider reused `fake:c1`, `fake:c2`… in every process, so worker
  turns merged unrelated threads in the local index.
- A provider payload that is not the expected shape outside the pure parsers (e.g. a 200
  interstitial page that is not JSON) escaped as a bare `JSONDecodeError`/`AttributeError`:
  agents got "Error executing tool" without a code and `ian_consult` lost every answer.
  Adapter calls now raise the typed `protocol_drift`, and parser drift names the provider
  by id (`gemini`, not `Gemini`).
- Gemini: when the model-list RPC was unavailable, `ian_ask(model=…)` claimed the model
  "is not available on this account" with an empty list; it is now `upstream_error`.
- Gemini draws images from a plain prompt, so such a turn was served from the answer
  cache without its `artifacts` (while `applied.images` said 1). Turns that produced
  files are no longer cached.
- `ian_job(action="cancel")` on an unknown id answered `cancelled: false` instead of
  `job_not_found`; `ian jobs <unknown id>` exited 0. Cancel also reports the job status.
- Agent-facing text named a non-existent `ian verify` command, and `ian_catalog` notes
  still said model/reasoning/tools selection was "pending" although it is accepted.

### Changed
- Leaner MCP schemas (−16 % tokens), compact `ian_catalog` (−48 %), `ian_conversations`
  folded into `ian_context()`.
- CI: actions pinned by commit SHA, `uv sync --locked`, a lowest-dependency job, a
  package job (twine check, `mcp-name` in the built metadata, `server.json` schema), and
  the smoke test also drives the `ian-mcp` entry point. Release: test gate and a pinned,
  checksum-verified `mcp-publisher`.

## 0.1.0 — 2026-11-05
- First release: Gemini, Claude.ai and ChatGPT providers, MCP + CLI, context layer,
  deliberation, multi-AI tasks and web workspace.
