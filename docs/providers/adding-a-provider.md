# Adding a web AI to IAN

A provider is a package exposing `provider` (an adapter or a factory) and registered under
the `ian.providers` entry-point group. **No core change is needed** — a third-party package
can add a provider by declaring the entry point in its own `pyproject.toml`:

```toml
[project.entry-points."ian.providers"]
mistral = "ian_mistral:provider"
```

## Contract (`ian.application.ports.ProviderAdapter`)
```python
class MyAdapter:
    info = ProviderInfo(id="mistral", name="Le Chat", home_url=..., login_url=...,
                        auth_cookies=("session",),           # proves "signed in"
                        capabilities=(CapabilitySpec(Capability.CHAT,
                                      CapabilityStatus.EXPERIMENTAL, (Rung.HTTP,)),))

    async def check_session(self, creds) -> str: ...        # cheap authenticated probe
    async def ask(self, request, creds, conversation) -> tuple[AskResult, dict]: ...
```
- Return the conversation state you need for the next turn as a plain dict; IAN persists it.
- Mutate `creds.cookies` / `creds.tokens` in place when you refresh; IAN saves them.
- Raise **typed** errors from `ian.domain.errors` — the recovery policy keys on types:
  `SessionStale` (HTTP refresh may fix), `NeedsMint` (needs a headless pass), `NeedsUser`,
  `QuotaExhausted`, `Challenge`, `ProtocolDrift`. Always give a `hint`.
- Never put credential values in exception messages, file names or logs.
- Keep wire-format code in a pure `protocol.py` and cover it with offline tests
  (see `tests/test_gemini_protocol.py`).

## Checklist
1. Research: auth material (httpOnly cookie vs. localStorage), anti-bot, lifetime → add a
   row to `docs/research/` with evidence and dates.
2. Start with `CHAT` as `EXPERIMENTAL`; flip to `VERIFIED` (with date) only after a live probe.
3. Honest capability matrix: `UNSUPPORTED` + note beats a capability that silently degrades.
