# Capability inventory — Gemini, ChatGPT, Claude.ai (2026-11-05)

Goal: give CLI/MCP agents each web app's real capabilities, not only chat.
Legend: **D** = demonstrated live on the user's accounts · **C** = seen in client code /
reference implementations, not yet exercised · **?** = hypothesis.

## ChatGPT (plan: plus)
| Capability | How the web app exposes it | Status |
|---|---|---|
| Model catalog | `GET /backend-api/models`: 19 visible slugs (gpt-6, gpt-6-thinking/instant/mini, gpt-5-6-*, *-sol/luna/terra/astra-wm, `research`), categories, default `gpt-6` | **D** (HTTP) |
| Choose model | URL `?model=<slug>` read by the client; reply metadata `model_slug` confirms | **D** (gpt-6-thinking) |
| Reasoning effort | per model `thinking_efforts` (standard / extended / …), `configurable_thinking_effort`; UI shows an effort button ("Medium") | catalog **D**, selection ? (no URL param found; UI control) |
| Tools per model | `enabled_tools`: search, canvas, image_gen_tool_enabled, tools/tools2 | **D** (HTTP) |
| Web search | tool `search`; `?hints=search` did **not** force it | ? |
| Deep research | model slug `research` | **C** |
| Image generation + download | `image_asset_pointer` → `/backend-api/files/download/{id}` | **D** |
| Image/file input | attach via the site UI; accepted MIME list in `product_features.attachments` | **D** (image) |
| Custom GPTs | `/backend-api/gizmos/bootstrap` (3 pinned); chat at `/g/<gizmo_id>` | list **D**, chat **C** |
| Projects | `/backend-api/gizmos/snorlax/sidebar` | list **D** |
| Account features | `/backend-api/accounts/check/…`: 65 flags (canvas, code_interpreter, search_tool, image_gen…) | **D** |
| History read | `/backend-api/conversations`, `/conversation/{id}` | **D** |
| Memory side effect | normal chats can write to memory (`recipient=bio`) | **D** |
Send path: the site's own UI in an ephemeral browser (security controls not forged).
The send request is issued from a worker, so it is not visible on the page's CDP Network;
results are verified from the conversation JSON instead.

## Claude.ai
| Capability | Status |
|---|---|
| Chat + continuation over HTTP | **D** — but only while Cloudflare accepts the client |
| Cloudflare | **D**: ~1–2 h after login every API call returned `403 cf-mitigated: challenge` ("Just a moment…"). Reusing a browser's `cf_clearance` in the HTTP client would be bypassing the protection → not done. Legitimate fallback: perform the same API calls *from inside the real page* (in-page fetch, `page` rung). |
| Models, extended thinking, web search, research, projects, styles, files, artifacts | **C** (completion body fields `model`, `tools`, …; `/projects`, `/list_styles`) — inventory blocked by the challenge until the page transport exists |

## Gemini
| Capability | Status |
|---|---|
| Chat + continuation over HTTP | **D** |
| Session recovery via `mint` (headless relaunch of the dedicated profile) | **D** (2026-11-05: signed-out session → mint → answer, 12.3 s) |
| Model catalog | RPC `otAQ7b` (GET_USER_STATUS) `body[15]` models, `[16]`/`[17]` tier/capability flags — **C**; live call attempt returned 405 (request shape) |
| Choose model | header `x-goog-ext-525001261-jspb` with per-account model id + capacity — **C** |
| Image gen (+2K download RPC `c8o8Fe`), Veo video, deep research (tasks `Jba3ib`…), Gems (`CNgdBe`…), memories, file upload (content-push), quota (`qpEbW`/`aPya6c`) | **C** (gemini_webapi, AGPL — knowledge only) |

## Incidents (and fixes) found while inventorying
1. **Gemini session died ~1 h after a successful soak probe** (fresh 01:53, 02:57 → signed-out
   03:03). Cause not demonstrated (candidates: an HTTP RotateCookies, the state migration).
   Recovery did *not* trigger because a cached-token request got service error **1096**,
   classified as a generic error. Fix: 1096 → drop tokens, `SessionStale` → policy → mint.
   Verified live.
2. **Ad-hoc diagnostic scripts must go through `IanService`** (lock + save): calling a
   session object directly can rotate cookies and discard the new value.
3. **ChatGPT concurrent use**: the user's own chats appear in the same list while IAN runs;
   registration matches the prompt text, never "the latest conversation".

## Step 1 done — dual transport (2026-11-05)
`_sdk/transport.py`: adapters are written once against `request()`; `with_page_fallback`
runs them over HTTP and, on a browser challenge, from inside the real page (in-page
`fetch`, browser-owned headers untouched), with a 30-min HTTP cool-down and one page reload
on an intermittent in-browser check. `WebSession` never sends bot-protection clearance
cookies (`cf_clearance`, `__cf_bm`, `_cfuvid`, `__cflb`).
Measured with no clearance cookies: Gemini chat over HTTP (10.6 s); ChatGPT reads over HTTP;
Claude.ai HTTP challenged → page: chat "C-OK" 3.75 s, continuation "ROBLE" 3.84 s.
In-browser check on claude.ai was intermittent: once stuck on "Un momento…" for 30 s, next
open passed in 2 s.

## Stages 3-5 — options, jobs, files (2026-11-06): what was demonstrated
| Provider | Demonstrated live | Evidence used for `applied` |
|---|---|---|
| Claude.ai | `model` (completion + conversation), `web_search` tool (`web_search_v0`), text file inline + image upload, rejection of unknown tools | `message_start.model`; `tool_use:web_search` blocks; file count |
| Claude.ai | `paprika_mode` is a conversation setting (`PUT` → 202), NOT a completion field (400 "Extra inputs are not permitted"); no thinking block observed on Sonnet 5.5 for the test prompt | reported as `thinking_block_seen` |
| ChatGPT | `?model=gpt-5-6-instant` honoured; with `web_search`, ChatGPT itself switched `gpt-6-instant` → `gpt-6-thinking` | `model_slug`, `web.run` tool call |
| ChatGPT | GPT `g-gFt1ghYJl` (Logo Creator) via `/g/<id>`; GPT chats are not in the general list → id taken from the page URL | conversation `gizmo_id` |
| ChatGPT | tools are chips inside the composer text; clearing the composer after selecting deleted them (fixed) | — |
| ChatGPT | Deep research now runs as the **Deep Research App** (`connector_openai_deep_research`, widget `internal://deep-research`): IAN starts it (verified), but the report is shown in its panel and was not appended to the conversation after 25+ min | `applied.deep_research`, `report_in_text=false` |
| Gemini | model selection: header + `inner[79]` model number; reply names the model that answered (Flash-Lite/Pro/Argon/Flash) | label found in the reply |
| Gemini | `3.8 Flash` (model number 1) hung without `inner[79]`; with it answers (74 s, slow) | — |
| Gemini | file upload (content-push) text + image; image generation downloaded over HTTP (JPEG) | file answer; artifact bytes |
| all | background jobs over MCP: `ian_ask(background)` → `job_id` → `ian_job` → done/failed with typed error; dead-process jobs → `interrupted` | job store |
