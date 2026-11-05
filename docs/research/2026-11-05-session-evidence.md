# Session evidence — does IAN need a permanently running browser? (2026-11-05)

**Short answer: no, for most providers.** The browser is needed to *mint* a session
(interactive login) and occasionally to *re-mint* what HTTP can't renew. Runtime traffic
is plain HTTP. Exceptions today: Grok and MS Copilot (browser-only anti-bot).

The first IAN design (MV3 extension as the primary transport) was rejected for jumping
from "the old repo's cookie path broke" to "the service needs a browser". This document
separates **repository limitations** from **service limitations** with evidence.

## 1. Measurements on this machine (Windows 11, Chrome 156)

| # | Experiment | Result |
|---|---|---|
| M1 | `nlm` (notebooklm-mcp-cli 0.13) session minted by login in a *dedicated* Chrome profile over CDP; last browser use 53.5 h earlier (profile dir mtime unchanged). Called `notebook_list` with no Chrome running. | ✅ OK. `auth.json` rewritten on use; Chrome process count unchanged; fresh `__Secure-1PSIDRTS` (TTL 600 s) obtained over plain httpx. |
| M2 | Same 53-cookie jar → `GET https://gemini.google.com/app` with plain `httpx` (no TLS impersonation). | ✅ HTTP 200, no login wall, `SNlM0e`, `cfb2h`, `FdrFJe`, `qKIAYe` present. |
| M3 | Same jar → one `StreamGenerate` turn, minimal 3-slot inner payload. | ✅ HTTP 200 in 3.1 s, correct answer. |
| M4 | IAN `GeminiAdapter` (curl_cffi, Chrome impersonation), borrowed jar: 2-turn conversation (`tools/probe_gemini_borrowed.py`). | ✅ 4.2 s + 4.3 s; turn 2 recalled turn-1 fact; same `cid`. |
| M5 | Full stack: MCP client spawns `ian mcp` over stdio → `ian_ask` new + continue, `ian_providers`, `ian_conversations`, error path (`tools/e2e_mcp.py`). | ✅ All tools; errors arrive as `is_error` with code + hint. |

Cookie facts observed in the jar (names only, never values):
`__Secure-1PSID/3PSID` (~390 d), `__Secure-1PSIDTS/3PSIDTS` (~1 y expiry but *server-side*
freshness ~8 h if not rotated, per nlm #316), `__Secure-1PSIDRTS/3PSIDRTS` (600 s),
`*SIDCC`, per-host `OSID`/`__Secure-OSID` (notebook.google.com, myaccount…).

**Conclusion M1–M5:** Gemini works over HTTP. The old `gemini-web-api` pain (rotation
"logged Chrome out") was caused by *sharing* the session with the user's everyday browser —
rotating a cookie invalidates the other holder's copy. A session owned by one client only
does not have that failure mode.

## 2. What the service actually enforces (researched)

**Google DBSC — Device Bound Session Credentials** (GA on Chrome/Windows for personal
accounts, rollout from 2026-05-25; no admin opt-out):
- Binding is initiated by the server at login and only happens if the *browser* has
  secure key storage (TPM). Bound sessions need periodic proof-of-key → exported cookies
  die in ~1–8 h and *PSIDTS cannot be renewed from a non-browser client.
  Evidence: Gemini-API README + PR #310, #319; notebooklm-mcp-cli #248, #316;
  gemini-web-to-api #82.
- Firefox has no DBSC; Firefox-minted sessions are reported stable for weeks
  (Gemini-API #319 comment 2026-08-30; nlm #294).
- M1 shows a CDP-launched dedicated Chrome profile session alive 53 h with HTTP-only
  upkeep → such sessions may not be bound either. **Unconfirmed — spike S1.**
- ⇒ **The decisive variable is how the session is minted**, not HTTP vs. browser.

**Rotation:** plain-httpx `RotateCookies` refreshes `*SIDCC` only (nlm `cookie_rotation.py`
docstring, #316); gemini_webapi rotates PSIDTS with curl_cffi Chrome impersonation (and that
is what logged the browser out in the old repo) → impersonation may matter (S1).
Rotating more often than ~10 min looks automated (gemini-web-to-api #82) → IAN rotates at
most every 10 min + jitter, and **never** rotates a borrowed session.

**Workspace accounts:** relaunching a profile after API use got the session revoked
(nlm #330); identity re-confirmation redirects (#332). → `IAN_DISABLE_MINT=1` escape hatch;
the recovery policy never mints more than once per turn.

**Media:** gemini_webapi downloads generated images over HTTP with cookies (2K via an RPC);
no 403 reports there. The old repo's 403s (lh3, usercontent OSID) need re-testing with a
full jar + `authuser` → spike S2.

## 3. Other providers (code + issue trackers, late 2026)

| Provider | Pure HTTP at runtime | What still needs a browser | Reference (stars, last push) |
|---|---|---|---|
| Claude.ai | Yes — `sessionKey` + Chrome TLS impersonation | first login | Xerxes-2/clewdr (1.3k, 2026-11-01) |
| ChatGPT | Partial-yes — sentinel `chat-requirements`, PoW (FNV/SHA3) and Turnstile `dx` VM are computable in code; `X-Conduit-Token` for images | occasional `cf_clearance`; sentinel changes every few weeks | basketikun/chatgpt2api (6.8k, 2026-10-25) |
| DeepSeek | Yes — WASM PoW → `x-ds-pow-response` | none; risk-scoring logouts (#35) | Fly143/deepseek-free-api (2026-11-01) |
| Qwen | Yes — JWT + JS-generated `ssxmod_itna` cookies | none | Rfym21/Qwen2API (2026-10-18) |
| Perplexity | Partial — Cloudflare 403s on WS/SSE | clearance refresh | helallao/perplexity-ai (2k, 2026-10-08) |
| Grok | **No (now)** — Castle.io fingerprint token; without it → 200 with gibberish (honeypot), #1102 | in-page execution | chenyme/grok2api (7.9k) |
| MS Copilot | No/partial | in-page execution | gpt4free |

Cross-cutting:
1. Cloudflare-fronted services require Chrome TLS impersonation (curl_cffi / wreq).
2. The real killer is fingerprint + account risk scoring, not expiry: one real account,
   stable IP, consistent UA/device-id, polite cadence.
3. httpOnly-cookie auth (ChatGPT, Claude, Perplexity, Grok) needs a browser/CDP to extract;
   localStorage tokens (DeepSeek, Qwen, Kimi) are one JS line.
4. Only repos with commits in the last month still work → budget per-provider maintenance.

## 4. Prior-art repositories (why IAN is its own codebase)

| Repo | Approach | Take-away |
|---|---|---|
| local `gemini-web-api` (Py) | cookies from the user's Chrome + MV3 extension tab pool | Many hard-won Gemini lessons (see its CLAUDE.md); shared-session rotation design error |
| HanaokaYuzu/Gemini-API (Py, **AGPL**) | cookie RPC, curl_cffi chrome145 | Most complete Gemini protocol knowledge; AGPL → knowledge only, no code |
| ntthanh2603/gemini-web-to-api (Go, MIT) | pasted cookies; `/admin/cookies` push | Rotation cadence lesson (#82) |
| cromat/chatgpt-web-session-proxy (TS) | pure DOM in a real Chrome over CDP | Proves the `page` rung for ChatGPT; no files/images/streaming |
| PleasePrompto/notebooklm-mcp (TS) | Patchright stealth, `state.json`, optional password auto-login | Rejected patterns: plaintext cookie file, passwords in env, stealth patches |
| jacob-bd/notebooklm-mcp-cli (Py, MIT) | dedicated-profile CDP login → httpx; headless refresh fallback; optional in-page transport | The model IAN generalises: HTTP-first, browser-on-demand |

## 5. Open spikes (tracked in the plan)
- **S1** session minting: dedicated CDP Chrome vs. Chrome with DBSC disabled vs. Firefox
  import — 72 h soak with HTTP-only upkeep (hourly probe), with and without impersonated rotation.
- **S2** Gemini image (2K) + video download over HTTP with the full jar.
- **S3** Claude.ai, **S4** ChatGPT, **S5** DeepSeek/Qwen over HTTP; **S6** Grok via `page`.
