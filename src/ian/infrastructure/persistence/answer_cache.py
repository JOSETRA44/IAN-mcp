"""Answer cache: identical plain questions are not sent twice within a TTL.

Keyed by provider + every option that changes the answer + a digest of the prompt.
Only plain "ask" / first-round deliberation turns are cacheable (the service decides);
anything time-sensitive or expensive (web search, files, images, research, tasks,
continuations) is never cached.
"""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS answer_cache (
  key TEXT PRIMARY KEY, provider TEXT NOT NULL, result TEXT NOT NULL, created_at REAL NOT NULL);
"""


class SqliteAnswerCache:
    def __init__(self, db: Path):
        self.db = db
        with closing(sqlite3.connect(db)) as c:
            c.executescript(_SCHEMA)

    def get(self, key: str, max_age_s: float) -> tuple[dict[str, Any], float] | None:
        with closing(sqlite3.connect(self.db, timeout=10)) as c:
            row = c.execute("SELECT result, created_at FROM answer_cache WHERE key=?",
                            (key,)).fetchone()
        if not row or time.time() - row[1] > max_age_s:
            return None
        return json.loads(row[0]), row[1]

    RETENTION_S = 7 * 24 * 3600  # longer than any sensible TTL; keeps the table small

    def put(self, key: str, provider: str, result: dict[str, Any]) -> None:
        now = time.time()
        with closing(sqlite3.connect(self.db, timeout=10)) as c, c:
            c.execute("INSERT OR REPLACE INTO answer_cache VALUES (?,?,?,?)",
                      (key, provider, json.dumps(result, ensure_ascii=False), now))
            c.execute("DELETE FROM answer_cache WHERE created_at < ?", (now - self.RETENTION_S,))
