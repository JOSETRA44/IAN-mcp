# Why `ian login gemini` is rejected ("este navegador o aplicación puede no ser seguro")

Investigation 2026-11-05 · Chrome 156.0.8078.81 · Windows 11 · nlm 0.13.0 → 0.16.0.
**Status: fixed by adopting nlm's launch configuration as a whole (A/B-proven); the single responsible factor is not isolated.** A first conclusion ("Google rejects any sign-in
in a CDP-controlled Chrome") was an overgeneralisation and is retracted below.

## Demonstrated
| # | Fact | Evidence |
|---|---|---|
| D1 | IAN's real login (human typing; IAN polling browser-target `Storage.getCookies`) went `ServiceLogin → /v3/signin/identifier → /v3/signin/rejected`, twice | History DB of IAN's dedicated profile |
| D2 | Rejection happens at the identifier step, also for a non-existent address | screenshot + history, probe runs |
| D3 | A probe that **types over CDP attached to the page** is rejected with every entry tried (bare ServiceLogin, official Gemini params, Gemini's own button, NotebookLM entry) | 4 runs |
| D4 | nlm 0.13.0 on a fresh profile reported "Successfully authenticated" with 1 cookie (signed-out landing treated as logged in) — **bug #350, fixed in 0.15.3** | run + CHANGELOG |
| D5 | The user's `nlm login` (0.16.0, 2026-11-05 19:19) did **not** visit accounts.google.com: it re-extracted an existing session (profile signed in since 2026-06-09 / 09-22) | History DB |
| D6 | nlm's Chrome launch is identical in 0.13.0 and 0.16.0 | `diff` of `launch_chrome_process` |
| D7 | nlm's tracker has no "insecure browser" reports; #350 records a verified fresh login (2026-10-05) | `gh issue list` |

## Retracted
- "Google rejects any fresh sign-in under CDP" — contradicted by D7; D3 only shows that
  *page-attached CDP typing* is rejected, so that probe cannot discriminate variants.
- "Entry URL is not the cause" — was concluded from D3, an invalid oracle. **Reopened.**
- "nlm still signs in fresh today" was never measured either (D4 was the 0.13 bug, D5 a re-extraction).

## Differences IAN vs nlm during interactive sign-in (hypotheses)
| | IAN 0.1 | nlm 0.13–0.16 |
|---|---|---|
| H1 entry | bare `accounts.google.com/ServiceLogin?continue=…` | product URL → product's own sign-in redirect |
| H2 initial page | URL passed on the command line | no URL; `PUT /json/new?url=` after start |
| H3 CDP traffic | browser target, `Storage.getCookies`, new socket / 2 s | page target, `Runtime.enable`+`evaluate` / 0.5 s |
| H4 flags | `--remote-debugging-port=0` | fixed port + `--remote-allow-origins` |
| H5 process | stdout/stderr → DEVNULL | PIPE + `CREATE_NEW_PROCESS_GROUP` |

## Comparable test — human-typed A/B (`tools/login_ab.py`, 2026-11-05)
| Variant | Entry | Start URL | Port | CDP client | Result |
|---|---|---|---|---|---|
| ian | bare ServiceLogin | command line | 0 | browser poll | **rejected** |
| ian-product | product | command line | 0 | browser poll | **rejected** → H1 not sufficient |
| ian-nopoll | bare ServiceLogin | command line | 0 | none | **rejected** → H3 not the cause |
| nlm | product | `PUT /json/new` | fixed + allow-origins | page poll | **accepted** (full sign-in to SetSID) |
| plain | bare ServiceLogin | command line | no debugging | none | **accepted** |
Remaining candidates (H2, H4, H5) were not bisected: an automated CDP-typed oracle confirmed
the split (nlm-style not rejected, ian-style rejected) but reaching the next step triggered a
2-step-verification prompt on the user's real account, so bisection was stopped.
**Fix:** `cdp._launch` now reproduces the nlm configuration in full; `interactive_login` opens the
product page and finishes only when back on the product host with the auth cookies.

## End-to-end validation after the fix (2026-11-05)
Fresh `ian login gemini` in IAN's own dedicated profile (no NotebookLM material), human sign-in:
- login completed; validated over HTTP (`fresh`); Chrome closed; 0 Chrome processes afterwards.
- vault: 56 cookies, `owner=ian`, `minted_by=cdp-chrome`, no plaintext cookie value on disk.
- with Chrome closed, new processes: `ian status` fresh · CLI new turn + continuation
  (turn 2 recalled the keyword, same cid, ~4–5 s) · MCP stdio `ian_ask` new + continue.
- Found and fixed: a DNS timeout surfaced as a raw curl traceback after 120 s → now 15 s
  connect timeout, one retry, typed `UpstreamError` (never `SessionStale`, so no needless mint).
Not yet measured: session lifetime with HTTP-only upkeep (spike S1, multi-day).

## Claude.ai (2026-11-05)
- DevTools-launched profile, "Continue with Google": Google sign-in **succeeded** (pwd + 2FA +
  SetSID, two accounts) through `/gsi/transform`, then **claude.ai** showed *"este navegador no
  fue verificado"* and never set `sessionKey` (profile cookies + history; user report).
  → The nlm launch configuration satisfies Google but not claude.ai's own check.
- Fix: `login_mode="plain"` — a completely normal Chrome on IAN's dedicated profile (no
  debugging port) while the human signs in (email code); after the window is closed IAN reads
  the session headless for a few seconds (`read_profile_session`).
- Result: login `fresh`; CLI new turn + continuation ("GIRASOL" recalled, same conversation,
  1.4–2.2 s), MCP stdio new + continuation, `ian consult` gemini+claude — all over HTTP with
  0 Chrome processes.
