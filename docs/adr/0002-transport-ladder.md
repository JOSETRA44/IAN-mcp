# ADR-0002 — HTTP-first transport ladder (`http` → `mint` → `page`)

**Status:** accepted (2026-11-05)

## Decision
Each provider declares, per capability, which rungs it supports (`CapabilitySpec.rungs`):

| Rung | What runs | Browser |
|---|---|---|
| `http` | direct HTTP, impersonated TLS, tokens computed in code | none |
| `mint` | dedicated profile launched **headless for seconds** to re-issue what HTTP cannot (PSIDTS, cf_clearance), then closed | seconds |
| `page` | execute inside a live page (same-origin fetch / DOM) for device-bound sessions or browser-only anti-bot | while needed, idle-closed |

The application starts at the lowest rung; escalation is decided by
`application/policies.py::next_recovery` from **typed** errors only
(`SessionStale` → one HTTP retry; `SessionStale`/`NeedsMint` → at most one mint;
otherwise raise with an actionable hint). Never by matching provider wording.

## Why
Evidence shows runtime HTTP works for Gemini, NotebookLM, Claude.ai, ChatGPT (with in-code
sentinel), DeepSeek, Qwen; the browser is only needed to mint or re-mint, and permanently
only for Grok/Copilot today. A permanent browser costs RAM, focus-stealing windows, staleness
bugs (old repo: idle tabs died after ~10 min) and is slower (~4 s vs. DOM polling).

## Consequences
- An MV3 extension into the user's everyday browser is an *optional* future rung, not core.
- Mint never loops (Workspace revocation risk, nlm #330) and can be disabled with
  `IAN_DISABLE_MINT=1`.
