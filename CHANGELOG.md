# Changelog

All notable changes. Versions follow [SemVer](https://semver.org/); dates are UTC.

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
