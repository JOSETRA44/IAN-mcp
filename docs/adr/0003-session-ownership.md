# ADR-0003 — IAN owns dedicated sessions; one rotation owner per account

**Status:** accepted (2026-11-05)

## Decision
1. Sessions are minted by the user signing in once in a **dedicated IAN browser profile**
   (`IAN_HOME/profiles/<provider>/<account>`), or imported (e.g. from Firefox). IAN never
   reads or rotates the user's everyday browser session.
2. `Credentials.owner`: `"ian"` (IAN may rotate/mint) or `"borrowed"` (someone else owns
   it — never rotated, never minted; on expiry → `NeedsUser`).
3. One turn per account at a time, **across processes** (`EncryptedFileVault.lock`), and
   credentials are re-read inside the lock: each agent runs its own `ian mcp`, and rotating
   a Google cookie invalidates the previous value.
4. Rotation at most every 10 min + jitter.
5. No password storage, no captcha solving, no stealth patches. Challenges go to the user.

## Security at rest
AES-256-GCM per entry, key in the OS keyring (Windows Credential Manager caps blobs at
~2.5 KB, a Google jar is ~20 KB, so only the key lives there). Associated data binds each
blob to its (provider, account). File names are hashes — never credential values
(gemini_webapi names cache files after `__Secure-1PSID`, which leaks it via any path print).
All error text that leaves the process passes through `redact()`.

## Trade-off
An unbound (non-DBSC) session is more exposed to theft than a TPM-bound one; that is the
price of not needing a browser. Mitigated by encryption at rest and loopback-only exposure.

## Why not a daemon (yet)
The plan's daemon existed to give rotation a single owner. A cross-process lock achieves
that guarantee with fewer moving parts; a daemon returns when long-running jobs
(`ian_delegate`, video) must outlive an agent's MCP process.
