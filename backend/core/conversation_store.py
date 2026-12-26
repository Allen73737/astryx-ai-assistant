"""Conversation store — every exchange is kept, searchable, and survives restarts.

  · On startup the orchestrator reloads the recent turns, so "and what about tomorrow?" still makes sense
    after Astryx restarts, and the chat window shows where you left off.
  · <HISTORY>search|query</HISTORY> finds past conversations ("what did we decide about the budget?").
  · <HISTORY>recent|days</HISTORY> lists what was discussed lately.

Storage: data/conversations.db (SQLite with a full-text index). Local only.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "conversations.db"
RESUME_WITHIN_S = 12 * 3600


class ConversationStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        DB.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.execute("CREATE TABLE IF NOT EXISTS turns (id INTEGER PRIMARY KEY, ts REAL, role TEXT, content TEXT)")
            try:
                con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS turns_fts USING fts5(content, content='turns', content_rowid='id')")
                con.execute("CREATE TRIGGER IF NOT EXISTS turns_ai AFTER INSERT ON turns BEGIN "
                            "INSERT INTO turns_fts(rowid, content) VALUES (new.id, new.content); END")
                self.fts = True
            except sqlite3.OperationalError:   # SQLite built without FTS5: plain LIKE search instead
                self.fts = False

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(DB, check_same_thread=False)

    def add(self, role: str, content: str) -> None:
        if not content.strip():
            return
        with self._lock, self._conn() as con:
            con.execute("INSERT INTO turns (ts, role, content) VALUES (?, ?, ?)", (time.time(), role, content[:8000]))

    def recent_turns(self, limit: int) -> list[dict]:
        """The latest turns, oldest first — only if the last one is recent enough to still be 'this conversation'."""
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT ts, role, content FROM turns ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        if not rows or time.time() - rows[0][0] > RESUME_WITHIN_S:
            return []
        return [{"ts": ts, "role": r, "content": c} for ts, r, c in reversed(rows)]

    def search(self, query: str, limit: int = 8) -> list[dict]:
        q = query.strip()
        if not q:
            return []
        with self._lock, self._conn() as con:
            if self.fts:
                terms = " OR ".join(f'"{w}"' for w in re.findall(r"\w{3,}", q)) or f'"{q}"'
                rows = con.execute(
                    "SELECT t.id, t.ts, t.role, snippet(turns_fts, 0, '«', '»', '…', 24) FROM turns_fts "
                    "JOIN turns t ON t.id = turns_fts.rowid WHERE turns_fts MATCH ? ORDER BY rank LIMIT ?",
                    (terms, limit)).fetchall()
            else:
                rows = con.execute("SELECT id, ts, role, substr(content, 1, 240) FROM turns WHERE content LIKE ? "
                                   "ORDER BY id DESC LIMIT ?", (f"%{q}%", limit)).fetchall()
        return [{"id": i, "ts": ts, "role": r, "snippet": s} for i, ts, r, s in rows]

    def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "recent").split("|")]
        action = parts[0].lower()
        if action == "search" and len(parts) > 1:
            hits = self.search(parts[1])
            if not hits:
                return f"No past conversation mentions “{parts[1]}”."
            return "Past conversations:\n" + "\n".join(
                f"- {datetime.fromtimestamp(h['ts']):%d %b %Y %H:%M} ({h['role']}): {h['snippet']}" for h in hits)
        days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 3
        since = time.time() - days * 86400
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT ts, content FROM turns WHERE role = 'user' AND ts > ? ORDER BY id DESC LIMIT 40",
                               (since,)).fetchall()
        if not rows:
            return f"No conversations in the last {days} days."
        return f"What the user asked in the last {days} days:\n" + "\n".join(
            f"- {datetime.fromtimestamp(ts):%a %d %b %H:%M}: {c[:140]}" for ts, c in rows)


conversation_store = ConversationStore()
