# ChatGPT web over HTTP — what is demonstrated (2026-11-05)

Session: IAN-owned, minted with `login_mode=plain` (normal Chrome on IAN's profile,
human sign-in); cookies `__Secure-next-auth.session-token.0/.1`; plan `plus`; session
expiry reported 2027-02-04. All requests below: curl_cffi, no browser running.

## Demonstrated
| Request | Result |
|---|---|
| `GET /api/auth/session` | 200, `accessToken` present |
| `GET /backend-api/me` (Bearer) | 200 |
| `GET /backend-api/conversations?limit=3` (Bearer) | 200, 3 items |
| `POST /backend-api/sentinel/chat-requirements` (Bearer) | 200; `proofofwork.required=True`, `turnstile.required=True`, `so.required=True` (`collector_dx`/`snapshot_dx`: browser telemetry); token expires after 540 s |
| `POST /backend-api/f/conversation` without those proofs | **403** "Unusual activity has been detected from your device" |
| `POST /backend-api/conversation` without those proofs | **403** same message |

## Conclusion
Reading works over pure HTTP. Sending requires a proof-of-work, a Turnstile token and a
browser-telemetry snapshot generated client-side. Producing them outside a browser is
circumventing ChatGPT's bot protection; IAN does not do that. ChatGPT CHAT/CONVERSATION are
therefore `unsupported` with this reason, and the provider exposes session/read only.

Two probe sends were enough to raise an "unusual activity" flag on the account: do not
repeat them.

## Options considered and declined by the user
- persistent hidden browser driving the site's own UI (`page` rung) — rejected: a
  permanent Chrome is too heavy for a CLI/MCP tool;
- OpenAI's official Codex CLI on the same plan — rejected: different product.
