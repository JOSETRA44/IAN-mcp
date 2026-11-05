"""SQLite conversation index. One short-lived connection per call: several IAN
processes (one per agent) share the file, and WAL mode keeps readers unblocked."""

from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from ian.domain.models import Conversation
from ian.infrastructure import paths

_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY,
  provider TEXT NOT NULL,
  account TEXT NOT NULL,
  title TEXT NOT NULL,
  state TEXT NOT NULL,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  turns INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_conv_provider ON conversations(provider, updated_at);
"""


class SqliteConversationRepo:
    def __init__(self, db: Path | None = None):
        self.db = db or paths.db_path()
        with closing(self._connect()) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(_SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db, timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def get(self, conversation_id: str) -> Conversation | None:
        with closing(self._connect()) as c:
            row = c.execute("SELECT * FROM conversations WHERE id=?", (conversation_id,)).fetchone()
        return self._row(row) if row else None

    def save(self, conversation: Conversation) -> None:
        conv = conversation
        with closing(self._connect()) as c, c:
            c.execute(
                "INSERT INTO conversations VALUES (?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "title=excluded.title, state=excluded.state, updated_at=excluded.updated_at, "
                "turns=excluded.turns",
                (conv.id, conv.provider, conv.account, conv.title, json.dumps(conv.state),
                 conv.created_at.isoformat(), conv.updated_at.isoformat(), conv.turns))

    def list(self, provider: str | None = None, limit: int = 20) -> list[Conversation]:
        q, args = "SELECT * FROM conversations", []
        if provider:
            q, args = q + " WHERE provider=?", [provider]
        q += " ORDER BY updated_at DESC LIMIT ?"
        with closing(self._connect()) as c:
            rows = c.execute(q, [*args, limit]).fetchall()
        return [self._row(r) for r in rows]

    @staticmethod
    def _row(r: sqlite3.Row) -> Conversation:
        return Conversation(
            id=r["id"], provider=r["provider"], account=r["account"], title=r["title"],
            state=json.loads(r["state"]), created_at=datetime.fromisoformat(r["created_at"]),
            updated_at=datetime.fromisoformat(r["updated_at"]), turns=r["turns"])
