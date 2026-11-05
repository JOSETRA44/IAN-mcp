# IAN — Web-AI sessions as tools for terminal agents (MCP + CLI)

## Context
Terminal agents (Claude Code, Codex, OpenCode, Gemini CLI, AGY…) should use the user's own
web-plan sessions of ChatGPT, Gemini, Claude.ai, Perplexity, DeepSeek, Qwen, Grok… — no API
keys — as tools: prompts, multi-turn chats, image generation, file analysis, long-task
delegation, multi-AI second opinions. Must scale to *many* providers. Workdir
`C:\Users\USER\source\MCPs\IAN-mcp` is empty. OpenAI-compatible HTTP endpoint: later phase.
User requirement: **no permanent browser dependency wherever technically viable**, without
losing features or stability. A first draft (MV3 extension as primary) was rejected as
under-evidenced; this plan is rebuilt on measured evidence.

## Evidence (full write-up → `docs/research/` in Phase 0)
**Own measurements on this machine (2026-11-05):**
1. `nlm` (notebooklm-mcp-cli 0.13) session, created by login in a *dedicated* Chrome profile
   over CDP, last browser use 53 h earlier → `notebook_list` OK **with no Chrome running**;
   it maintained itself over plain httpx (RotateCookies + page re-scrape; new
   `__Secure-1PSIDRTS`, 600 s TTL).
2. **Same cookie jar → gemini.google.com over plain httpx** (no TLS impersonation): `GET /app`
   200 with `SNlM0e/cfb2h/FdrFJe`; `StreamGenerate` **200 in 3.1 s, correct answer**.
⇒ Gemini runtime needs no browser. The old repo's breakage came from *sharing* the session with
the user's daily Chrome (rotation logged it out) — a design error, not a service limit.

**Researched (code + issues):**
- **DBSC** (Device Bound Session Credentials) is GA on Chrome/Windows since 2026-05 for personal
  Google accounts: sessions *created in a TPM-backed Chrome* get bound; exported cookies then
  die in ~1-8 h and PSIDTS can't be renewed over HTTP (Gemini-API README/PR #310/#319,
  notebooklm-mcp-cli #248/#316, gemini-web-to-api #82). Firefox-created sessions are reported
  stable for weeks. Our measurement (1) suggests CDP-launched dedicated profiles may also stay
  unbound → **the decisive variable is how the session is minted**, to be confirmed by spike S1.
- Rotating PSIDTS too often is flagged as automation (gemini-web-to-api #82: ≥10 min, default
  daily). Workspace accounts may revoke on profile relaunch (nlm #330/#332).
- All Gemini features exist over HTTP in gemini_webapi (chat, stream, upload, image gen +
  2K download via RPC, video, deep research, gems, model list) — limit is session life only.

| Provider | Pure HTTP at runtime | Browser needed for | Reference (stars, last push) |
|---|---|---|---|
| Gemini / NotebookLM | **Yes (measured)** | minting an unbound session; fallback PSIDTS re-mint | gemini_webapi (AGPL), notebooklm-mcp-cli (MIT) |
| Claude.ai | Yes (sessionKey + Chrome TLS impersonation) | first login only | Xerxes-2/clewdr 1.3k, 2026-11-01 |
| ChatGPT | Partial-yes: sentinel PoW + Turnstile `dx` VM computable in code; `X-Conduit-Token` for images | occasional `cf_clearance`; sentinel changes ~every few weeks | basketikun/chatgpt2api 6.8k, 2026-10-25 |
| DeepSeek | Yes (WASM PoW `x-ds-pow-response`) | none; account risk-scoring is the risk | Fly143/deepseek-free-api, 2026-11-01 |
| Qwen | Yes (JWT + JS-generated `ssxmod` cookies) | none | Rfym21/Qwen2API, 2026-10-18 |
| Perplexity | Partial (Cloudflare 403s) | clearance refresh | helallao/perplexity-ai 2k, 2026-10-08 |
| Grok | **No (now)**: Castle.io fingerprint token, honeypot replies | in-page execution | chenyme/grok2api 7.9k |
| MS Copilot | No/partial | in-page execution | gpt4free |
Cross-cutting: Cloudflare-fronted services require **Chrome TLS impersonation**; killers are
fingerprint/account scoring, not expiry → one real account, stable IP, consistent
UA/device-id, polite rotation. Expect per-provider maintenance cycles of weeks.

## Core decision: HTTP-first, browser-on-demand (per provider *and* per capability)
Each provider declares a **transport ladder**; the runtime picks the lowest viable rung and
escalates only on evidence (typed auth errors), then steps back down:
1. **`http`** — direct calls with an impersonated Chrome TLS client; tokens (PoW, Turnstile VM,
   ssxmod) computed in code. Default for Gemini, NotebookLM, Claude, ChatGPT, DeepSeek, Qwen.
2. **`mint`** — launch the provider's *dedicated* profile headless for seconds to re-mint what HTTP
   can't (PSIDTS, cf_clearance, fresh login cookies), extract via CDP, **close it**.
3. **`page`** — execute inside a live page (CDP `Runtime.evaluate` same-origin fetch, or DOM
   driving) for device-bound sessions or providers with browser-only anti-bot (Grok, Copilot).
   Browser auto-closes after idle timeout.
(An MV3 extension bridge to the user's everyday browser is an optional *later* rung, not core.)

**Session ownership rules:** IAN owns dedicated sessions (one login per provider-account in an
IAN-managed profile, or imported from Firefox); never shares/rotates the user's daily browser
session; **one rotation owner** (daemon) with jittered, rate-limited refresh; auth state
machine per account `fresh → stale (http refresh) → needs_mint (headless) → needs_user`
(surfaced to the agent as an actionable MCP error: "run `ian login gemini`").
Login is always interactive by the user (no password storage, no captcha solving). Unbound
sessions trade DBSC theft-protection for longevity → credentials encrypted at rest (Windows
DPAPI/Credential Manager via `keyring`; 0600 file fallback), never logged, redacted errors.

## Language: Python 3.12 (revised from TS, because the evidence moved the core to HTTP)
- The hard core is now HTTP + anti-bot: **curl_cffi** (best-in-class Chrome TLS impersonation)
  is Python; nearly every maintained reference client is Python (gemini_webapi,
  notebooklm-mcp-cli, chatgpt2api, perplexity-ai, deepseek-free-api) → porting cost minimal.
- Official MCP Python SDK (FastMCP), Playwright/CDP for `mint`/`page`, `uvx` distribution works
  with Claude Code/Codex/OpenCode; strict typing via pyright + pydantic.
- JS-only anti-bot pieces (DeepSeek WASM, Qwen ssxmod generator) run via `wasmtime`/embedded JS
  or a ported implementation, isolated behind a `ChallengeSolver` port.
- Licenses: implement our own adapters from documented knowledge; do not vendor AGPL code.

## Architecture (Clean Architecture, single `uv` project, `src/ian/`)
```
domain/        Provider, Capability{status verified|experimental|unsupported, verified_at,
               rung}, Account, Session(state machine), Conversation, Message, Attachment,
               Artifact, Job; typed errors (NotLoggedIn, SessionStale, NeedsMint, Challenge,
               QuotaExhausted{reset_hint}, ProtocolDrift, Timeout)
application/   ports: ProviderAdapter, SessionStore, CredentialVault, BrowserLauncher,
               ChallengeSolver, ConversationRepo, JobRepo, ArtifactStore
               use cases: Ask, GenerateImage, Consult(fan-out), Delegate, Get/CancelJob,
               ListConversations, DescribeProviders, Login, RefreshSessions, Verify
               policies: transport-ladder escalation, account selection/failover,
               per-account concurrency + media lock, quota cooldowns, refresh scheduler
infrastructure/
  net/         impersonated HTTP client (curl_cffi), SSE + batchexecute parsers
  browser/     CDP launcher (dedicated profiles, headless mint, page executor), Firefox import
  security/    keyring vault, redaction
  persistence/ sqlite (conversations, jobs, verifications), filesystem artifacts
providers/     one package per service: manifest (capabilities × rung), adapter, solvers
               gemini/ notebooklm/ chatgpt/ claude/ deepseek/ qwen/ perplexity/ grok/ …
               + `_sdk/`: base adapter, shared Google auth, generic `page` DOM driver
               (selector config) so browser-only services are ~40-line configs
interfaces/    cli (typer: login, ask, image, consult, jobs, providers, doctor, verify,
               install --client claude|codex|opencode|gemini), mcp (FastMCP), daemon
```
Third-party providers plug in via Python entry points (`ian.providers`) — no core change.
Process model: small local **daemon** (loopback, token-auth) owns sessions/rotation/jobs/
browser lifecycle; `ian mcp` (stdio, one per agent) and the CLI are thin clients that
auto-start it. Required because N agents' MCP processes must not rotate the same cookies
concurrently (rotation invalidates the previous value).

## MCP surface (Anthropic tool-design guidance: few, high-level, namespaced, concise output,
actionable errors, `outputSchema`/structured content)
`ian_ask` {provider, prompt, conversation_id|"new", files[], model, mode chat|search|
reasoning|deep_research, account, wait_seconds, response_format} → text + conversation_id +
artifacts, or job_id · `ian_generate_image` → saved paths · `ian_consult` {providers[],
prompt} → side-by-side answers · `ian_delegate` → job (deep research, video, long tasks) ·
`ian_job` status|result|cancel · `ian_conversations` list|get|export · `ian_providers` →
live capability matrix, session state, quotas. Resources `ian://providers`,
`ian://conversations/{id}`; prompts `second_opinion`, `research`. Web output labeled untrusted.

## Phases
0. **Evidence spikes (time-boxed, results → `docs/research/*.md` + ADRs):**
   S1 Gemini session minting: dedicated CDP-Chrome vs Chrome with DBSC feature off vs Firefox
   import — measure survival over 72 h with HTTP-only upkeep (soak script, hourly probe).
   S2 Gemini media over HTTP: image 2K + video download with the jar.
   S3 Claude.ai HTTP chat + upload. S4 ChatGPT sentinel/PoW/Turnstile chat + image.
   S5 DeepSeek + Qwen. S6 Grok via `page` rung.
1. Skeleton: domain/application, daemon, CLI, MCP, vault, ladder policy, fake provider; tests.
2. Gemini + NotebookLM adapters (shared Google auth; all capabilities).
3. Claude.ai, ChatGPT adapters. 4. DeepSeek, Qwen, Perplexity. 5. `page` rung + Grok/Copilot +
   generic DOM driver; `docs/providers/adding-a-provider.md`.
6. consult/delegate/jobs polish; 7. OpenAI-compatible HTTP adapter; optional extension rung.
Learning-mode contribution points: ladder escalation policy, account failover policy.

## Verification
- pytest unit tests for domain/application with fake adapters; recorded-response contract
  tests per provider (protocol drift detected offline).
- `ian verify --provider X` runs live capability probes, regenerates `docs/capabilities.md`
  (status, rung used, latency, date) and `docs/limitations.md`; S1 soak results kept.
- MCP Inspector, then real registration (`claude mcp add ian -- uvx ian mcp`, `codex mcp add`,
  OpenCode config) and live calls of `ian_ask`, `ian_consult`, `ian_generate_image`.
- Security checks: no secret in logs/paths (grep test), vault round-trip, loopback-only daemon.
