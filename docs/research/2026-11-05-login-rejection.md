# Why `ian login gemini` is rejected ("este navegador o aplicación puede no ser seguro")

Investigation 2026-11-05 · Chrome 156.0.8078.81 · Windows 11 · nlm 0.13.0 → 0.16.0.
**Status: root cause NOT yet demonstrated.** A first conclusion ("Google rejects any sign-in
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

## Comparable test (pending, human-typed)
`tools/login_ab.py` launches throwaway profiles: `ian` (exact IAN), `nlm` (exact nlm
sequence, Gemini URL), `ian-product` (H1/H2), `ian-nopoll` (H3), `plain` (no debug flag,
control). A human types a non-existent address; the verdict is read from each profile's
History. Results will be recorded here.
