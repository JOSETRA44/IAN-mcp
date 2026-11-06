"""Spike S1: how long does an IAN-owned session live with HTTP-only upkeep?

Every `--every` minutes (jittered) it runs the same authenticated probe production uses
(`IanService.provider_status`: re-scrape app tokens, polite RotateCookies) and appends one
JSON line to IAN_HOME/soak/<provider>-<account>.jsonl. No browser is ever launched by the
probe itself (mint is disabled), so a failure means HTTP upkeep alone was not enough.
Logs states and timings only — never cookie or token values.

Usage: uv run python tools/soak.py gemini --hours 72 --every 60
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import time
from datetime import UTC, datetime

os.environ["IAN_DISABLE_MINT"] = "1"

from ian.container import service
from ian.infrastructure import paths


async def main(provider: str, account: str, hours: float, every: float) -> None:
    out = paths.home() / "soak" / f"{provider}-{account}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()
    first_failure = None
    while time.time() - started < hours * 3600:
        t0 = time.monotonic()
        try:
            status = await service().provider_status(provider, account)
        except Exception as exc:  # network etc. — recorded, not fatal
            status = {"session": "probe_error", "detail": type(exc).__name__}
        row = {"ts": datetime.now(UTC).isoformat(timespec="seconds"),
               "age_h": round((time.time() - started) / 3600, 2),
               "session": status.get("session"), "detail": status.get("detail"),
               "probe_s": round(time.monotonic() - t0, 2)}
        if row["session"] != "fresh" and first_failure is None:
            first_failure = row["ts"]
        row["first_failure"] = first_failure
        with out.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps(row, ensure_ascii=False), flush=True)
        await asyncio.sleep(every * 60 * random.uniform(0.85, 1.15))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("provider")
    ap.add_argument("--account", default="default")
    ap.add_argument("--hours", type=float, default=72)
    ap.add_argument("--every", type=float, default=60, help="minutes between probes")
    a = ap.parse_args()
    asyncio.run(main(a.provider, a.account, a.hours, a.every))
