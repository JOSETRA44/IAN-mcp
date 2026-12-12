# Security

IAN holds the keys to your web AI accounts. This is how it protects them, and how to
report a problem.

## What IAN stores, and where
- **Sessions** (cookies/tokens) live in `<IAN_HOME>/vault/` (default `~/.ian`), each one
  encrypted with AES-GCM. The key is kept in the OS keyring (Windows Credential Manager,
  macOS Keychain, Secret Service); without a keyring it is a `0600` key file next to the
  vault, or `IAN_VAULT_KEY` (base64) for CI/containers. IAN picks the key that actually
  opens the stored sessions and never creates a new key over existing ones; if no
  reachable key opens them (e.g. a locked keyring) it reports `vault_unreadable`.
- **File names are hashes**; no credential value appears in logs, errors, paths or test
  output (`redact()` filters agent-facing text).
- **Your passwords are never seen or stored**: you sign in yourself in a dedicated browser
  profile; IAN keeps only the resulting session.
- The local database (`ian.sqlite3`) contains your tasks, the turn log and excerpts of
  your conversations used for context search. It never leaves your machine.

## Network surface
- `ian ui` binds to loopback only, requires a per-process token for every API call and
  refuses requests whose `Host` is not a loopback name (DNS rebinding), so another site in
  your browser cannot drive it or spend your quota.
- `ian mcp` / `ian-mcp` speak MCP over stdio only (no listening socket).
- IAN talks only to the AI services you signed in to.

## Account safety
IAN never rotates a session another browser still uses (`--borrowed`), backs off and
pauses sends when a service rate-limits the account, and never retries a send blindly
(it could duplicate a prompt). Keep volumes human-scale: automated use may conflict with
a service's terms.

## Reporting a vulnerability
Please **do not open a public issue**. Use GitHub's private vulnerability reporting
("Security" → "Report a vulnerability") on
<https://github.com/JOSETRA44/IAN-mcp>. You will get an answer within 7 days.
