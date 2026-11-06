"""Local full-text index of the user's conversations across providers (SQLite FTS5).

Why local and lexical (no model calls): reading history over HTTP costs no web-plan quota,
and an index that summarises with an LLM would spend that quota and could misstate what was
said. Passages keep their provenance (provider, conversation, role, time) so excerpts can
never be detached from their source. The database lives under ~/.ian (user-only).
"""

from __future__ import annotations

import re
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from ian.domain.models import RemoteConversation, TranscriptMessage

_SCHEMA = """
CREATE TABLE IF NOT EXISTS ctx_conversations (
  provider TEXT NOT NULL, native_id TEXT NOT NULL, title TEXT NOT NULL,
  updated_at REAL NOT NULL, synced_at REAL NOT NULL, messages INTEGER NOT NULL,
  PRIMARY KEY (provider, native_id)
);
CREATE VIRTUAL TABLE IF NOT EXISTS ctx_passages USING fts5(
  text, title, provider UNINDEXED, native_id UNINDEXED, role UNINDEXED,
  seq UNINDEXED, created_at UNINDEXED,
  tokenize = "unicode61 remove_diacritics 2"
);
CREATE TABLE IF NOT EXISTS ctx_sync (provider TEXT PRIMARY KEY, synced_at REAL NOT NULL);
"""
PASSAGE_CHARS = 600


@dataclass(frozen=True, slots=True)
class Passage:
    provider: str
    native_id: str
    title: str
    role: str
    seq: int
    text: str
    created_at: float | None
    score: float  # lower is better (bm25)


def split_passages(text: str, size: int = PASSAGE_CHARS) -> list[str]:
    """Paragraph-aware chunks of at most ~`size` characters."""
    out, buf = [], ""
    for para in re.split(r"\n\s*\n", text.strip()):
        para = para.strip()
        while len(para) > size:  # hard-wrap very long paragraphs at a space
            cut = para.rfind(" ", 0, size)
            cut = cut if cut > size // 2 else size
            if buf:
                out.append(buf)
                buf = ""
            out.append(para[:cut].strip())
            para = para[cut:].strip()
        if len(buf) + len(para) + 2 <= size:
            buf = f"{buf}\n\n{para}" if buf else para
        else:
            if buf:
                out.append(buf)
            buf = para
    if buf:
        out.append(buf)
    return [p for p in out if p]


def fts_query(text: str) -> str:
    """Safe FTS5 query: words only (OR-combined, prefix-matched), no operators injected."""
    words = [w for w in re.findall(r"\w{2,}", text.lower()) if not w.isdigit() or len(w) > 2]
    return " OR ".join(f'"{w}"*' for w in dict.fromkeys(words)) or '""'


class SqliteContextIndex:
    def __init__(self, db: Path):
        self.db = db
        with closing(self._c()) as c:
            c.executescript(_SCHEMA)

    def _c(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db, timeout=10)

    # ---- writes ----------------------------------------------------------------------

    def known(self, provider: str) -> dict[str, float]:
        with closing(self._c()) as c:
            return dict(c.execute("SELECT native_id, updated_at FROM ctx_conversations "
                                  "WHERE provider=?", (provider,)).fetchall())

    def store(self, conv: RemoteConversation, messages: list[TranscriptMessage]) -> int:
        rows = []
        seq = 0
        for m in messages:
            for chunk in split_passages(m.text):
                rows.append((chunk, conv.title, conv.provider, conv.native_id, m.role, seq,
                             m.created_at))
                seq += 1
        with closing(self._c()) as c, c:
            c.execute("DELETE FROM ctx_passages WHERE provider=? AND native_id=?",
                      (conv.provider, conv.native_id))
            c.executemany("INSERT INTO ctx_passages VALUES (?,?,?,?,?,?,?)", rows)
            c.execute("INSERT OR REPLACE INTO ctx_conversations VALUES (?,?,?,?,?,?)",
                      (conv.provider, conv.native_id, conv.title, conv.updated_at,
                       time.time(), len(messages)))
        return len(rows)

    def append(self, conv: RemoteConversation, messages: list[TranscriptMessage]) -> None:
        """Add turns to a conversation (local capture of IAN's own turns)."""
        with closing(self._c()) as c, c:
            row = c.execute("SELECT max(seq) FROM ctx_passages WHERE provider=? AND "
                            "native_id=?", (conv.provider, conv.native_id)).fetchone()
            seq = (row[0] + 1) if row and row[0] is not None else 0
            rows = []
            for m in messages:
                for chunk in split_passages(m.text):
                    rows.append((chunk, conv.title, conv.provider, conv.native_id, m.role,
                                 seq, m.created_at))
                    seq += 1
            c.executemany("INSERT INTO ctx_passages VALUES (?,?,?,?,?,?,?)", rows)
            old = c.execute("SELECT title, messages FROM ctx_conversations WHERE provider=? "
                            "AND native_id=?", (conv.provider, conv.native_id)).fetchone()
            c.execute("INSERT OR REPLACE INTO ctx_conversations VALUES (?,?,?,?,?,?)",
                      (conv.provider, conv.native_id, old[0] if old else conv.title,
                       conv.updated_at, time.time(), (old[1] if old else 0) + len(messages)))

    def mark_synced(self, provider: str) -> None:
        with closing(self._c()) as c, c:
            c.execute("INSERT OR REPLACE INTO ctx_sync VALUES (?,?)", (provider, time.time()))

    def last_sync(self, provider: str) -> float:
        with closing(self._c()) as c:
            row = c.execute("SELECT synced_at FROM ctx_sync WHERE provider=?",
                            (provider,)).fetchone()
        return row[0] if row else 0.0

    # ---- reads -----------------------------------------------------------------------

    def search(self, query: str, providers: list[str] | None = None,
               limit: int = 40) -> list[Passage]:
        sql = ("SELECT provider, native_id, title, role, seq, text, created_at, "
               "bm25(ctx_passages, 1.0, 2.0) FROM ctx_passages WHERE ctx_passages MATCH ?")
        args: list[object] = [fts_query(query)]
        if providers:
            sql += f" AND provider IN ({','.join('?' * len(providers))})"
            args += providers
        sql += " ORDER BY bm25(ctx_passages, 1.0, 2.0) LIMIT ?"
        args.append(limit)
        with closing(self._c()) as c:
            rows = c.execute(sql, args).fetchall()
        return [Passage(r[0], r[1], r[2], r[3], int(r[4]), r[5], r[6], float(r[7]))
                for r in rows]

    def passages(self, provider: str, native_id: str) -> list[Passage]:
        with closing(self._c()) as c:
            rows = c.execute("SELECT provider, native_id, title, role, seq, text, created_at "
                             "FROM ctx_passages WHERE provider=? AND native_id=? "
                             "ORDER BY seq", (provider, native_id)).fetchall()
        return [Passage(r[0], r[1], r[2], r[3], int(r[4]), r[5], r[6], 0.0) for r in rows]

    def conversation(self, provider: str, native_id: str) -> tuple[str, float] | None:
        with closing(self._c()) as c:
            row = c.execute("SELECT title, updated_at FROM ctx_conversations WHERE "
                            "provider=? AND native_id=?", (provider, native_id)).fetchone()
        return (row[0], row[1]) if row else None
