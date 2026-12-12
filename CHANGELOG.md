# Changelog

All notable changes. Versions follow [SemVer](https://semver.org/); dates are UTC.

## Unreleased

### Fixed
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

### Changed
- CI: actions pinned by commit SHA, `uv sync --locked`, a lowest-dependency job, a
  package job (twine check, `mcp-name` in the built metadata, `server.json` schema), and
  the smoke test also drives the `ian-mcp` entry point. Release: test gate and a pinned,
  checksum-verified `mcp-publisher`.

## 0.2.0 — 2026-11-07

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

### Fixed
- ChatGPT: tool `@mention` prefix broke send registration; new image requests landed
  in an old thread (the menu's image entry navigates to an existing conversation).
- MCP turns recorded as `cli`; provider-internal tool ids in metrics.
- Installed packages: `ian install skill` (skill now shipped in the package), durable MCP
  command under `uvx`/`pipx`, browser detection on Linux/macOS, `mcp>=2.3` requirement.

### Changed
- Leaner MCP schemas (−16 % tokens), compact `ian_catalog` (−48 %), `ian_conversations`
  folded into `ian_context()`.

## 0.1.0 — 2026-11-05
- First release: Gemini, Claude.ai and ChatGPT providers, MCP + CLI, context layer,
  deliberation, multi-AI tasks and web workspace.
