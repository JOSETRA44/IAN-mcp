# ADR-0001 — Python 3.12 as the implementation language

**Status:** accepted (2026-11-05) · supersedes an earlier TypeScript draft

## Context
The first draft chose TypeScript because the core was going to be a browser extension.
Measurements (docs/research/2026-11-05-session-evidence.md) moved the core to **HTTP with
Chrome TLS impersonation plus in-code anti-bot tokens**, with the browser only on demand.

## Decision
Python 3.12+, `uv`, strict typing (pyright) and ruff.

## Why
- `curl_cffi` is the most mature Chrome TLS/HTTP2 impersonation library; Node needs native
  bindings to Go/Rust clients, Go has `utls` but then the reference code must be ported.
- Nearly every maintained reverse-engineered client is Python (gemini_webapi,
  notebooklm-mcp-cli, chatgpt2api, perplexity-ai, deepseek-free-api) → lowest porting cost
  and fastest reaction to upstream protocol changes, which is the dominant maintenance cost.
- Official MCP Python SDK (v2, `MCPServer`), Playwright/CDP available, `uvx`/`uv tool`
  distribution works with Claude Code, Codex, OpenCode and Gemini CLI.

## Consequences
- JS-only anti-bot pieces (DeepSeek WASM PoW, Qwen ssxmod) run behind a `ChallengeSolver`
  port (wasmtime / embedded JS / ported code).
- AGPL references (gemini_webapi) are used as knowledge only; no code is vendored.
