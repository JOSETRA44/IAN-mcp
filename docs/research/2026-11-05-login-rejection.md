# Why `ian login gemini` is rejected ("este navegador o aplicación puede no ser seguro")

Investigation 2026-11-05 · Chrome 156.0.8078.81 · Windows 11 · Firefox 159 installed.

## Evidence
1. **Real failed attempt** (History DB of IAN's dedicated profile):
   `ServiceLogin → /v3/signin/identifier → /v3/signin/rejected`, twice — right after the
   email step, before any password or challenge.
2. **Credential-free reproduction:** a non-existent address is also sent to
   `/v3/signin/rejected` → Google judges the browser, not the account.
3. **The entry URL is not the cause.** Same Chrome and flags, four entries, all rejected:
   bare `ServiceLogin` (IAN's), the official Gemini parameters, Gemini's own "Iniciar
   sesión" button, and NotebookLM's entry exactly as notebooklm-mcp-cli does it.
4. **notebooklm-mcp-cli is not a counter-example today.** Its only fresh sign-in on this
   machine was **2026-06-09**; the 2026-09-22 re-auth used `accountchooser` (no email
   step) and still required passkey + video selfie. Running the real `nlm login` on a fresh
   profile today ends in a **false "Successfully authenticated" with 1 cookie** — its
   `is_logged_in()` treats the signed-out landing page as logged in. Its launch flags and
   CDP usage are essentially identical to IAN's.

## Root cause
**The user was asked to sign in inside a browser under DevTools remote control (CDP).**
Google's sign-in now rejects that at the identifier step; it did not in June, which is why
nlm's old session misled the comparison. This is a design error in IAN, not a Gemini
quirk: login pages of every major provider treat automated browsers as untrusted, and
"Sign in with Google" on other services goes through the same Google page.

## Fix direction
- **Interactive login happens in a normal, non-automated browser window** on a dedicated
  IAN profile. No debugging port, no automation attached while the human signs in.
- IAN reads the resulting session from that profile only **after** the user finishes
  (window closed), and validates it with a real authenticated request — never with a URL
  heuristic.
- Dedicated Firefox profile is the simplest such browser here: its profile storage can be
  read after sign-in without attaching any automation. Chrome remains possible for
  providers where that is preferable.
- Per-provider **session extractors** (cookies, localStorage tokens, post-login exchanges)
  instead of the current cookie-only, Google-shaped model.
- The `mint` rung is re-evaluated per provider; it must never run an interactive login.

## Scope boundary
IAN uses sessions the user created themselves. It does not implement ways to defeat a
provider's bot detection, device binding or attestation; where a provider requires those,
the capability is marked unsupported/`page` and documented as such.
