"""Recovery policy for the transport ladder (ADR-0002).

When a turn fails with a session-type error, the use case asks this policy what to do
next. Keeping the decision here — not inside each adapter — means every provider gets
the same, testable behaviour, and changing it is a one-file edit.
"""

from __future__ import annotations

from enum import StrEnum

from ian.domain.errors import IanError, NeedsMint, SessionStale


class Recovery(StrEnum):
    RETRY = "retry"  # refresh over HTTP (cheap) and try the same turn again
    MINT = "mint"  # run a short headless browser pass, then retry
    RAISE = "raise"  # give up; surface the typed error (with its hint) to the agent


def next_recovery(
    error: IanError, attempt: int, *, can_mint: bool, already_minted: bool
) -> Recovery:
    """Decide how to react to `error` on the `attempt`-th try (1 = first failure).

    Constraints that shaped this (see docs/research/2026-11-05-session-evidence.md):
    - an HTTP refresh is cheap but cannot renew Google's PSIDTS freshness cookie;
    - a mint launches a browser (seconds, visible CPU) and on some Workspace
      accounts a relaunch got the session revoked (nlm #330) — so never loop on it;
    - every extra attempt spends the user's web quota and looks more automated.
    """
    if isinstance(error, SessionStale) and attempt == 1:
        return Recovery.RETRY
    if isinstance(error, (SessionStale, NeedsMint)) and can_mint and not already_minted:
        return Recovery.MINT
    return Recovery.RAISE


# ---- account protection ------------------------------------------------------------

# Measured 2026-11-06: agents retried a rate-limited ChatGPT twice per run, and every send
# may still run on the service while prolonging the limit. After a typed rate-limit /
# quota error, no new sends to that provider for this long.
RATE_LIMIT_COOLDOWN_S = 10 * 60


def cooldown_until(turns: list, provider: str, now: float) -> float | None:
    """When the provider's protective pause ends, or None. Based only on the last real
    (sent, finished) turn: a success after the error closes the pause at once."""
    finished = [t for t in turns if t.provider == provider and not t.cached
                and t.status in ("done", "failed")]
    last = max(finished, key=lambda t: t.started_at, default=None)
    if last is None or last.error_code != "quota_exhausted":
        return None
    until = (last.finished_at or last.started_at) + RATE_LIMIT_COOLDOWN_S
    return until if until > now else None
