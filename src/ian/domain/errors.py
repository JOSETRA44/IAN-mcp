"""Typed failures. Each carries a `hint` an agent can act on without guessing.

Policies key on these *types*, never on a provider's wording: the old gemini-web-api
phrase-matched Gemini's quota text and broke silently when Google reworded it.
"""

from __future__ import annotations


class IanError(Exception):
    code = "ian_error"

    def __init__(self, message: str, *, hint: str = "", provider: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.provider = provider

    def to_dict(self) -> dict[str, str | None]:
        return {"code": self.code, "message": self.message, "hint": self.hint,
                "provider": self.provider}


class UnknownProvider(IanError):
    code = "unknown_provider"


class CapabilityUnsupported(IanError):
    code = "capability_unsupported"


class NotLoggedIn(IanError):
    """No credentials stored for this provider/account."""

    code = "not_logged_in"


class SessionStale(IanError):
    """Credentials exist but the service rejected them; an HTTP refresh may fix it."""

    code = "session_stale"


class NeedsMint(IanError):
    """HTTP refresh is not enough; a short headless browser pass is required."""

    code = "needs_mint"


class NeedsUser(IanError):
    """Only an interactive login can recover (session revoked, identity challenge...)."""

    code = "needs_user"


class Challenge(IanError):
    """The service put up an anti-bot challenge IAN will not solve on the user's behalf."""

    code = "challenge"


class QuotaExhausted(IanError):
    code = "quota_exhausted"

    def __init__(self, message: str, *, reset_hint: str = "", **kw):
        super().__init__(message, **kw)
        self.reset_hint = reset_hint


class ProtocolDrift(IanError):
    """The service answered in a shape the adapter does not understand (it changed)."""

    code = "protocol_drift"


class UpstreamError(IanError):
    code = "upstream_error"


class ConversationNotFound(IanError):
    code = "conversation_not_found"
