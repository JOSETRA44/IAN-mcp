"""Observability from real data only: every number comes from the turn log.

Rules that keep the numbers honest:
- latency is measured over turns that were actually sent and finished (cached answers are
  counted separately and excluded from latency);
- percentiles need enough samples: p95 is reported only with n >= 5, otherwise null;
- health is derived from observed outcomes (consecutive failures, recency), and is
  "unknown" when there is no data in the window — never a guess. A failure streak means
  "down" only while it is recent (DOWN_RECENT_S); an old streak is "degraded", because
  the service may well have recovered and nothing has tested it since.
"""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Protocol

from ian.application.policies import cooldown_until
from ian.domain.models import TurnRecord

P95_MIN_SAMPLES = 5
CANONICAL_TOOLS = frozenset({"web_search", "deep_research", "image_generation", "files"})
DOWN_STREAK = 3  # consecutive failures that mean "down"…
DOWN_RECENT_S = 2 * 3600  # …if the last of them is this recent
DEGRADED_SUCCESS = 0.8


class TurnSource(Protocol):
    def turns_since(self, since: float) -> list[TurnRecord]: ...


def percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo), 2)


@dataclass(slots=True)
class LatencyStats:
    n: int = 0
    p50: float | None = None
    p95: float | None = None
    mean: float | None = None

    @classmethod
    def of(cls, values: list[float]) -> LatencyStats:
        if not values:
            return cls()
        return cls(len(values), percentile(values, 0.5),
                   percentile(values, 0.95) if len(values) >= P95_MIN_SAMPLES else None,
                   round(sum(values) / len(values), 2))


@dataclass(slots=True)
class ProviderMetrics:
    provider: str
    turns: int = 0
    done: int = 0
    failed: int = 0
    cached: int = 0
    success_rate: float | None = None
    latency: LatencyStats = field(default_factory=LatencyStats)
    models: dict[str, LatencyStats] = field(default_factory=dict)
    tools: dict[str, int] = field(default_factory=dict)
    rungs: dict[str, int] = field(default_factory=dict)
    errors: dict[str, int] = field(default_factory=dict)
    purposes: dict[str, int] = field(default_factory=dict)
    last_ok_at: float | None = None
    last_attempt_at: float | None = None
    last_error: dict[str, Any] | None = None
    consecutive_failures: int = 0
    health: str = "unknown"  # ok | degraded | down | unknown
    cooldown_until: float | None = None  # IAN refuses sends until then (account protection)


def _health(m: ProviderMetrics, now: float) -> str:
    if m.done + m.failed == 0:
        return "unknown"
    recent = m.last_attempt_at is not None and now - m.last_attempt_at <= DOWN_RECENT_S
    if m.consecutive_failures >= DOWN_STREAK and recent:
        return "down"
    if m.consecutive_failures >= 1 or (m.success_rate is not None
                                       and m.success_rate < DEGRADED_SUCCESS):
        return "degraded"
    return "ok"


class MetricsService:
    def __init__(self, source: TurnSource, clock=time.time):
        self.source = source
        self.clock = clock

    def judgements(self, hours: float = 24 * 30,
                   by: str = "human") -> dict[str, dict[str, int]]:
        """Verdicts on task results per provider (preferred / useful / wrong / unrated).
        by="human" counts what a person marked in the UI; by="agent" what agents recorded
        via MCP. Unrated results count only in the human view."""
        fn = getattr(self.source, "verdicts_since", None)
        if fn is None:
            return {}
        out: dict[str, Counter] = defaultdict(Counter)
        for provider, _approach, verdict, who in fn(self.clock() - hours * 3600):
            agent = who == "mcp"
            if by == "agent" and agent:
                out[provider][verdict] += 1
            elif by == "human" and not agent:
                out[provider][verdict or "unrated"] += 1
        return {p: dict(c) for p, c in sorted(out.items())}

    def providers(self, hours: float = 24 * 7) -> list[ProviderMetrics]:
        turns = self.source.turns_since(self.clock() - hours * 3600)
        by: dict[str, list[TurnRecord]] = defaultdict(list)
        for t in turns:
            by[t.provider].append(t)
        return [self._one(pid, rows) for pid, rows in sorted(by.items())]

    def _one(self, provider: str, rows: list[TurnRecord]) -> ProviderMetrics:
        m = ProviderMetrics(provider, turns=len(rows))
        latencies: list[float] = []
        per_model: dict[str, list[float]] = defaultdict(list)
        tools, rungs, errors, purposes = Counter(), Counter(), Counter(), Counter()
        for t in rows:
            purposes[t.purpose.split(":")[0]] += 1
            if t.cached:
                m.cached += 1
                continue
            if t.status == "done":
                m.done += 1
                m.last_ok_at = max(m.last_ok_at or 0, t.finished_at or t.started_at)
                if t.elapsed_s is not None:
                    latencies.append(t.elapsed_s)
                    per_model[t.model or "(default)"].append(t.elapsed_s)
                if t.rung:
                    rungs[t.rung] += 1
                for tool in (t.tools_used or "").split(","):
                    # canonical names only (rows written before canonicalisation held
                    # "images" and provider-internal tool ids)
                    tool = {"images": "image_generation"}.get(tool, tool)
                    if tool in CANONICAL_TOOLS:
                        tools[tool] += 1
            elif t.status == "failed":
                m.failed += 1
                errors[t.error_code or "unknown"] += 1
                if not m.last_error or t.started_at >= m.last_error["at"]:
                    m.last_error = {"code": t.error_code, "at": t.started_at,
                                    **({"message": t.error_message} if t.error_message else {})}
        finished = sorted((t for t in rows if not t.cached and t.status in ("done", "failed")),
                          key=lambda t: t.started_at)
        if finished:
            m.last_attempt_at = finished[-1].finished_at or finished[-1].started_at
        for t in reversed(finished):
            if t.status != "failed":
                break
            m.consecutive_failures += 1
        attempted = m.done + m.failed
        m.success_rate = round(m.done / attempted, 3) if attempted else None
        m.latency = LatencyStats.of(latencies)
        m.models = {k: LatencyStats.of(v) for k, v in sorted(per_model.items())}
        m.tools, m.rungs = dict(tools), dict(rungs)
        m.errors, m.purposes = dict(errors), dict(purposes)
        m.health = _health(m, self.clock())
        m.cooldown_until = cooldown_until(rows, provider, self.clock())
        return m

    def recent(self, hours: float = 24, limit: int = 40) -> list[dict[str, Any]]:
        """Latest turns, newest first — the raw evidence behind the aggregates."""
        rows = sorted(self.source.turns_since(self.clock() - hours * 3600),
                      key=lambda t: t.started_at, reverse=True)[:limit]
        return [{"id": t.id, "provider": t.provider, "model": t.model, "origin": t.origin,
                 "purpose": t.purpose, "status": "cached" if t.cached else t.status,
                 "elapsed_s": None if t.cached or t.elapsed_s is None else round(t.elapsed_s, 1),
                 "rung": t.rung, "tools": t.tools_used, "error_code": t.error_code,
                 "error_message": t.error_message,
                 "started_at": t.started_at, "task_id": t.task_id} for t in rows]

    def report(self, hours: float = 24) -> dict[str, Any]:
        """Everything the observability views need, in one call."""
        ms = self.providers(hours)
        sent = sum(m.done + m.failed for m in ms)
        return {
            "window_hours": hours,
            "totals": {"turns": sum(m.turns for m in ms), "sent": sent,
                       "failed": sum(m.failed for m in ms),
                       "cached": sum(m.cached for m in ms),
                       "success_rate": round(sum(m.done for m in ms) / sent, 3) if sent else None},
            "providers": [asdict(m) for m in ms],
            "judgements": self.judgements(max(hours, 24 * 30)),
            "agent_judgements": self.judgements(max(hours, 24 * 30), by="agent"),
            "recent": self.recent(hours),
        }

    def compact(self, hours: float = 24 * 7) -> dict[str, dict[str, Any]]:
        """Small per-provider health summary for agents (fits in a tool result)."""
        out = {}
        for m in self.providers(hours):
            out[m.provider] = {"health": m.health, "turns": m.done + m.failed,
                               "success_rate": m.success_rate, "p50_s": m.latency.p50,
                               **({"p95_s": m.latency.p95} if m.latency.p95 else {}),
                               **({"last_error": m.last_error["code"]} if m.last_error and
                                  m.consecutive_failures else {}),
                               **({"paused_for_s": int(m.cooldown_until - self.clock())}
                                  if m.cooldown_until else {})}
        return out
