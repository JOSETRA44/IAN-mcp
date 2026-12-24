"""Typed failures. Each carries a `hint` an agent can act on without guessing.

Policies key on these *types*, never on a provider's wording: the old gemini-web-api
phrase-matched Gemini's quota text and broke silently when Google reworded it.
"""

from __future__ import annotations

import contextlib
import functools
from collections.abc import Callable, Iterator

from ian.domain.redaction import redact


class IanError(Exception):
    code = "ian_error"

    def __init__(self, message: str, *, hint: str = "", provider: str | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.provider = provider

    def to_dict(self) -> dict[str, str | None]:
        """Agent/storage-facing form. Redacted here, once, so no caller can forget it
        (job and task records, consult answers and tool results all use this)."""
        return {"code": self.code, "message": redact(self.message), "hint": redact(self.hint),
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


class VaultUnreadable(NeedsUser):
    """The stored sessions cannot be decrypted with any key IAN can reach (the OS keyring
    is locked/unavailable in this session, IAN_VAULT_KEY differs, or an entry is damaged).
    IAN never mints a new key over existing sessions: that would orphan them silently."""

    code = "vault_unreadable"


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


def drift_guard[**P, R](name: str, provider: str
                         ) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator for pure wire-format parsers: a shape they do not expect (a list where a
    dict was, a missing key, a short array) becomes a typed ProtocolDrift instead of a
    TypeError/KeyError/IndexError that reaches the agent as a bare "Error executing tool".
    The message names the parser, never the payload (it may hold account data)."""

    def wrap(fn: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(fn)
        def guarded(*args: P.args, **kwargs: P.kwargs) -> R:
            with shape_errors_as_drift(provider, fn.__name__, name):
                return fn(*args, **kwargs)

        return guarded

    return wrap


@contextlib.contextmanager
def shape_errors_as_drift(provider: str, where: str, name: str | None = None
                          ) -> Iterator[None]:
    """The same rule at the adapter boundary: adapters also read service payloads outside
    `protocol.py` (`r.json()` of a 200 interstitial page, `.get` on a reshaped body), and
    such a failure must reach agents typed, not as a bare "Error executing tool"."""
    try:
        yield
    except (TypeError, KeyError, IndexError, AttributeError, ValueError) as exc:
        raise ProtocolDrift(
            f"{name or provider} answered in a shape IAN does not understand "
            f"({where}: {type(exc).__name__}).",
            hint="The web app changed. Retry once; if it persists, use another "
                 "provider and report it (IAN needs an update).",
            provider=provider) from exc


class UpstreamError(IanError):
    code = "upstream_error"


class ConversationNotFound(IanError):
    code = "conversation_not_found"


class NotFound(IanError):
    """A task, workspace or assignment id IAN does not know."""

    code = "not_found"


class BadRequest(IanError):
    """The arguments themselves are wrong; retrying unchanged cannot work."""

    code = "bad_request"


class NotReady(IanError):
    """Valid request, wrong moment: the target is still running or not finished yet."""

    code = "not_ready"
