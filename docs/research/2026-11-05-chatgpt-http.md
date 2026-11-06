# ChatGPT web over HTTP — protocol analysis (2026-11-05)

Session: IAN-owned (`login_mode=plain`), cookies `__Secure-next-auth.session-token.0/.1`,
plan `plus`, expiry 2027-02-04. Analysis of the live web client (41 entry bundles, 21 MB,
plus `backend-api/sentinel/sdk.js` → `sentinel/20260810913b/sdk.js`), read-only.

## 1. The real send flow (from the client code, bundle `956483…js`)
```
GET  /api/auth/session                         → accessToken (Bearer)
POST /sentinel/chat-requirements/prepare       {p: SentinelSDK.requirementsToken()}
       → {prepare_token, proofofwork{required,seed,difficulty}, turnstile{required,dx}, so{…}}
POST /sentinel/chat-requirements/finalize      {prepare_token, proofofwork, turnstile} → token
POST /f/conversation/prepare                    (conduit)
POST /f/conversation   headers OpenAI-Sentinel-{Chat-Requirements,Proof,Turnstile,SO}-Token
                       body {action, messages, parent_message_id, model, …} → SSE
```
My first HTTP probe skipped prepare/finalize/conduit, so its 403 alone proved nothing about
the protocol — the classification below is what settles it.

## 2. Classification of every requirement
| Requirement | Produced by | Class | Over HTTP without a browser? |
|---|---|---|---|
| Session cookie → Bearer `accessToken` | `/api/auth/session` | **protocol** | ✅ measured (200) |
| `/me`, list/read conversations | REST + Bearer | **protocol** | ✅ measured (200) |
| prepare/finalize/conduit call shapes, body, SSE, `oai-device-id`, parent ids | client code | **protocol** | ✅ implementable |
| `p` (requirements token) | `SentinelSDK.requirementsToken()`: base64 of a **browser-environment array** (navigator property enumeration, `hardwareConcurrency`, `jsHeapSizeLimit`, script srcs, languages, `performance.now`…) | **security control** (environment fingerprint) | only by fabricating a browser fingerprint |
| `proofofwork` answer | FNV-1a/murmur-mix hash loop **over that same fingerprint array** until the difficulty prefix matches; suffix `~S` | **security control** (cost + fingerprint) | only by fabricating it |
| `turnstile` token | Cloudflare Turnstile inside the SDK's `frame.html` iframe (`dx` = obfuscated VM program) | **security control** (bot detection) | only by emulating Turnstile |
| `OpenAI-Sentinel-SO-Token` | SDK "session observer" collector in the iframe (`collector_dx` / `snapshot_dx`) | **security control** (behavioural telemetry) | only by forging telemetry |

Nothing in the "security control" rows is a protocol detail: each exists to tell a real
browser from an automated client. Existing HTTP-only projects (e.g. basketikun/chatgpt2api)
get past them by fabricating the fingerprint array and emulating the Turnstile VM — i.e.
circumvention — and break whenever the SDK changes (their issue #422 needed a
`fix/sentinel-turnstile-2026-10` branch). IAN will not do this.

**Token harvesting** (let a browser compute the proofs, then replay them from an HTTP
client) is also circumvention: the proofs attest the browser that sends, and the session
observer would be attesting a different client.

## 3. Measured
| Request | Result |
|---|---|
| `GET /api/auth/session`, `/backend-api/me`, `/backend-api/conversations` | 200 |
| `POST /backend-api/sentinel/chat-requirements` | 200: proofofwork, turnstile and so all `required=True` |
| `POST /backend-api/(f/)conversation` without proofs | 403 "Unusual activity…" (do not repeat: it flags the account) |

## 4. Legitimate alternatives without a persistent Chrome
| Option | Browser | Verdict |
|---|---|---|
| Pure HTTP send | none | ❌ requires forging the four security tokens |
| Harvest tokens in a browser, send over HTTP | seconds | ❌ circumvention (see above) |
| **Ephemeral browser per message**: IAN's profile opens hidden, the site's own UI and SDK send the message, the answer is read, the browser closes | ~seconds per message | ✅ legitimate; cost to be measured |
| Reads (history, conversation content) over HTTP | none | ✅ verified |
| Persistent hidden browser | always | declined by the user |
| Codex CLI on the same plan | none | declined (different product) |
| OpenAI API key | none | out of IAN's scope (no API keys) |

## 5. Measured: "send-only" ephemeral browser (tools/measure_chatgpt_ephemeral.py)
IAN's profile opens off-screen; the site's own UI + unmodified sentinel SDK send; the browser
closes as soon as HTTP shows the server registered the message; id and answer over HTTP.
| | new conversation | continuation |
|---|---|---|
| composer ready | 3.2–3.4 s | ready only after the conversation hydrates (typing at 3 s was lost) |
| server registered (seen over HTTP) | 6.0 s | ✅ after waiting for hydration |
| browser closed | **6.5 s** | similar once ready |
| answer read over HTTP *after* the browser closed | ✅ `finished_successfully` at 15.4 s → generation continues server-side | ✅ recalled the number from turn 1 ("73914") |
Findings that shape the implementation:
- ChatGPT keeps a **composer draft per conversation**: an unsent prompt is appended to the
  next one (observed duplicate message) → clear the composer first; a send counts only when
  HTTP confirms it; never retry blindly.
- The URL keeps a temporary `local-chatgpt:` id → the real id comes from the HTTP list.
- Normal chats **update the account's memory** ("Memoria actualizada") — user-visible side
  effect; temporary chats avoid it but are not readable/continuable the same way (untested).
- DOM message selectors drifted (`[data-message-author-role]` = 0); reads never use the DOM.
Cost per send: one Chrome process for ~6–8 s; everything else (session, id, answer,
history) is pure HTTP. Not a persistent browser.

## 6. Implemented and verified live (2026-11-05)
`ian.providers.chatgpt` + generic `ian.providers._sdk.page.ephemeral_page`:
| Check | Result |
|---|---|
| CLI new conversation | "OK", 14.3 s end to end |
| continuation (same conversation) | "SAUCE" recalled, 13.0 s |
| image generation | 1254x1254 PNG (1.3 MB) downloaded over HTTP via `/backend-api/files/download/{id}`, 39 s |
| image input (attach that PNG) | "Un colibrí elaborado con la técnica artística del origami.", 25.7 s |
| MCP stdio new + continuation | "MCP CHATGPT OK" → "mcp chatgpt ok" |
| Chrome processes after every call | 0 |
Bug found by the live run and fixed: a turn holds intermediate assistant steps
(`reasoning_recap`, a `recipient=bio` memory call, its `tool` result) before the final
`channel=final, recipient=all` message; completion now requires that final message
(regression test `test_intermediate_steps_do_not_complete_the_turn`).
