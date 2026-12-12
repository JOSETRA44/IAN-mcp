# Contributing

## Set up
```bash
git clone https://github.com/JOSETRA44/IAN-mcp && cd IAN-mcp
uv sync --locked
uv run pytest -q && uv run ruff check src tests tools && uv run pyright
uv run python tools/ui_check.py        # web UI with real keyboard/mouse (needs Chrome)
uv run python tools/smoke_installed.py # after `uv tool install .`: the installed package
```
The offline suite needs no account (`fake` provider, isolated `IAN_HOME`). Read
[CLAUDE.md](CLAUDE.md) before touching authentication: its rules come from incidents.

## Rules that keep IAN safe
1. Never rotate or mint a `borrowed` session.
2. Every turn holds the cross-process account lock and re-reads credentials inside it.
3. Classify failures by type (`ian.domain.errors`), never by a provider's wording.
4. Wire formats live in pure `protocol.py` modules with offline tests; unknown shapes
   raise `ProtocolDrift`.
5. No credential values in logs, exceptions, paths or test output.
6. Do not copy code from AGPL projects (e.g. gemini_webapi): knowledge only.

## Adding a provider
A provider is a package exposing `provider()` that returns an adapter with `info`
(`ProviderInfo`: id, capabilities with verified/experimental status), `ACCEPTS`
(options it honours) and `async ask(request, creds, conversation)`. Optional ports:
`CatalogAdapter`, `HistoryAdapter`. Register it with an entry point — no core change:

```toml
[project.entry-points."ian.providers"]
myai = "my_package.myai:provider"
```
Start from `src/ian/providers/fake/` and `src/ian/providers/claude/` (HTTP) or
`chatgpt/` (send through the site's own UI). Mark a capability `verified` only after a
live check, and record the evidence under `docs/research/`.

## Pull requests
Small and focused, with tests. Describe what you verified live (provider, date) and what
is a hypothesis. Update `CHANGELOG.md`.
