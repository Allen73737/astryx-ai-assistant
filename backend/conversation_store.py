"""Astryx Omega Persistent Conversation, Task & Reminder Store (SQLite + FTS5).

Gives Astryx total continuity across sessions, restarts, and months of conversations.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from config import MEMORY_DIR


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _safe_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"*' for t in tokens[:10])


class ConversationStore:
    def __init__(self, db_path: Path = MEMORY_DIR / "conversations.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS conversations (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL DEFAULT 'New Directive',
                        summary TEXT NOT NULL DEFAULT '',
                        mode TEXT NOT NULL DEFAULT 'omega',
                        pinned INTEGER NOT NULL DEFAULT 0,
                        message_count INTEGER NOT NULL DEFAULT 0,
                        summarized_count INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        conversation_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        reasoning TEXT NOT NULL DEFAULT '',
                        tool_events TEXT NOT NULL DEFAULT '[]',
                        attachments TEXT NOT NULL DEFAULT '[]',
                        memories_saved TEXT NOT NULL DEFAULT '[]',
                        model TEXT NOT NULL DEFAULT '',
                        latency_ms INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                    );
                    CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

                    CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                        msg_id UNINDEXED,
                        conversation_id UNINDEXED,
                        role,
                        content
                    );

                    CREATE TABLE IF NOT EXISTS tasks (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        notes TEXT NOT NULL DEFAULT '',
                        priority TEXT NOT NULL DEFAULT 'medium',
                        status TEXT NOT NULL DEFAULT 'open',
                        due_at TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        completed_at TEXT NOT NULL DEFAULT ''
                    );

                    CREATE TABLE IF NOT EXISTS reminders (
                        id TEXT PRIMARY KEY,
                        message TEXT NOT NULL,
                        trigger_at TEXT NOT NULL,
                        repeat TEXT NOT NULL DEFAULT 'none',
                        fired INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL
                    );
                """)
                conn.commit()
            finally:
                conn.close()

    # ═══════════════════════════════════════════════════════════════════
    #  CONVERSATIONS
    # ═══════════════════════════════════════════════════════════════════

    def create_conversation(self, title: str = "New Directive", mode: str = "omega", conv_id: str | None = None) -> dict[str, Any]:
        cid = conv_id or f"conv_{uuid.uuid4().hex[:10]}"
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO conversations (id, title, mode, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                    (cid, title[:100], mode, now, now),
                )
                conn.commit()
                return dict(conn.execute("SELECT * FROM conversations WHERE id=?", (cid,)).fetchone())
            finally:
                conn.close()

    def ensure_conversation(self, conv_id: str | None = None, mode: str = "omega") -> dict[str, Any]:
        if conv_id:
            existing = self.get_conversation(conv_id)
            if existing:
                return existing
            return self.create_conversation(mode=mode, conv_id=conv_id)
        convs = self.list_conversations(limit=1)
        if convs:
            return convs[0]
        return self.create_conversation(mode=mode)

    def get_conversation(self, conv_id: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
                return dict(row) if row else None
            finally:
                conn.close()

    def list_conversations(self, limit: int = 50, search: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if search and search.strip():
                    like = f"%{search.strip()}%"
                    rows = conn.execute(
                        """SELECT DISTINCT c.* FROM conversations c
                           LEFT JOIN messages m ON m.conversation_id = c.id
                           WHERE c.title LIKE ? OR m.content LIKE ?
                           ORDER BY c.pinned DESC, c.updated_at DESC LIMIT ?""",
                        (like, like, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM conversations ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def update_conversation(
        self,
        conv_id: str,
        *,
        title: str | None = None,
        summary: str | None = None,
        summarized_count: int | None = None,
        pinned: bool | None = None,
        mode: str | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
                if not row:
                    return None
                conn.execute(
                    """UPDATE conversations SET title=?, summary=?, summarized_count=?, pinned=?, mode=?, updated_at=?
                       WHERE id=?""",
                    (
                        (title[:100] if title is not None else row["title"]),
                        (summary if summary is not None else row["summary"]),
                        (summarized_count if summarized_count is not None else row["summarized_count"]),
                        ((1 if pinned else 0) if pinned is not None else row["pinned"]),
                        (mode if mode is not None else row["mode"]),
                        _now_iso(),
                        conv_id,
                    ),
                )
                conn.commit()
                return dict(conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone())
            finally:
                conn.close()

    def delete_conversation(self, conv_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM messages_fts WHERE conversation_id=?", (conv_id,))
                cur = conn.execute("DELETE FROM conversations WHERE id=?", (conv_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    # ═══════════════════════════════════════════════════════════════════
    #  MESSAGES + CROSS-SESSION FTS5 RECALL
    # ═══════════════════════════════════════════════════════════════════

    def add_message(
        self,
        conv_id: str,
        role: str,
        content: str,
        *,
        reasoning: str = "",
        tool_events: list[dict[str, Any]] | None = None,
        attachments: list[dict[str, Any]] | None = None,
        memories_saved: list[str] | None = None,
        model: str = "",
        latency_ms: int = 0,
    ) -> dict[str, Any]:
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conv = conn.execute("SELECT * FROM conversations WHERE id=?", (conv_id,)).fetchone()
                if not conv:
                    conn.execute(
                        "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                        (conv_id, "New Directive", now, now),
                    )
                    title = "New Directive"
                    count = 0
                else:
                    title = conv["title"]
                    count = conv["message_count"]

                cur = conn.execute(
                    """INSERT INTO messages (conversation_id, role, content, reasoning, tool_events, attachments, memories_saved, model, latency_ms, created_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        conv_id,
                        role,
                        content,
                        reasoning or "",
                        json.dumps(tool_events or []),
                        json.dumps(attachments or []),
                        json.dumps(memories_saved or []),
                        model,
                        int(latency_ms),
                        now,
                    ),
                )
                msg_id = cur.lastrowid
                conn.execute(
                    "INSERT INTO messages_fts (msg_id, conversation_id, role, content) VALUES (?, ?, ?, ?)",
                    (str(msg_id), conv_id, role, content),
                )
                # Auto-title conversation from the first user prompt
                new_title = title
                if role == "user" and count == 0 and title in ("New Directive", "New Chat", ""):
                    clean = re.sub(r"\s+", " ", content.strip())
                    new_title = (clean[:56] + "…") if len(clean) > 56 else (clean or "New Directive")

                conn.execute(
                    "UPDATE conversations SET title=?, message_count=message_count+1, updated_at=? WHERE id=?",
                    (new_title, now, conv_id),
                )
                conn.commit()
                return self._parse_message(conn.execute("SELECT * FROM messages WHERE id=?", (msg_id,)).fetchone())
            finally:
                conn.close()

    def _parse_message(self, row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        for key in ("tool_events", "attachments", "memories_saved"):
            try:
                d[key] = json.loads(d[key] or "[]")
            except Exception:
                d[key] = []
        return d

    def get_messages(self, conv_id: str, limit: int = 200) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """SELECT * FROM (
                        SELECT * FROM messages WHERE conversation_id=? ORDER BY id DESC LIMIT ?
                    ) ORDER BY id ASC""",
                    (conv_id, limit),
                ).fetchall()
                return [self._parse_message(r) for r in rows]
            finally:
                conn.close()

    def get_context_window(self, conv_id: str, max_messages: int = 22) -> tuple[str, list[dict[str, Any]]]:
        """Return (rolling_summary, recent_messages) so Astryx stays sharp across infinite threads."""
        conv = self.get_conversation(conv_id)
        summary = conv["summary"] if conv else ""
        msgs = self.get_messages(conv_id, limit=max_messages)
        return summary, msgs

    def get_compaction_batch(self, conv_id: str, keep_recent: int = 16, min_batch: int = 8) -> tuple[str, list[dict[str, Any]], int] | None:
        """If unsummarized older messages exceed min_batch, return (existing_summary, batch, new_summarized_count)."""
        with self._lock:
            conv = self.get_conversation(conv_id)
            if not conv:
                return None
            total = conv["message_count"]
            already = conv["summarized_count"]
            target_end = total - keep_recent
            if target_end - already < min_batch:
                return None
            conn = self._connect()
            try:
                rows = conn.execute(
                    "SELECT * FROM messages WHERE conversation_id=? ORDER BY id ASC LIMIT ? OFFSET ?",
                    (conv_id, target_end - already, already),
                ).fetchall()
                batch = [self._parse_message(r) for r in rows]
                return conv["summary"], batch, target_end
            finally:
                conn.close()

    def search_past_conversations(self, query: str, exclude_conv_id: str | None = None, limit: int = 8) -> list[dict[str, Any]]:
        """Full-text search across every previous chat ever had with Astryx."""
        fts_q = _safe_fts_query(query)
        if not fts_q:
            return []
        with self._lock:
            conn = self._connect()
            try:
                sql = """
                    SELECT m.conversation_id, c.title, m.role, m.content, m.created_at
                    FROM messages_fts f
                    JOIN messages m ON m.id = CAST(f.msg_id AS INTEGER)
                    JOIN conversations c ON c.id = m.conversation_id
                    WHERE messages_fts MATCH ?
                """
                params: list[Any] = [fts_q]
                if exclude_conv_id:
                    sql += " AND m.conversation_id != ?"
                    params.append(exclude_conv_id)
                sql += " ORDER BY bm25(messages_fts), m.id DESC LIMIT ?"
                params.append(limit)
                try:
                    rows = conn.execute(sql, params).fetchall()
                    return [dict(r) for r in rows]
                except Exception:
                    return []
            finally:
                conn.close()

    # ═══════════════════════════════════════════════════════════════════
    #  TASKS & REMINDERS
    # ═══════════════════════════════════════════════════════════════════

    def create_task(self, title: str, notes: str = "", priority: str = "medium", due_at: str = "") -> dict[str, Any]:
        tid = f"task_{uuid.uuid4().hex[:8]}"
        prio = priority.lower() if priority.lower() in {"low", "medium", "high", "critical"} else "medium"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO tasks (id, title, notes, priority, status, due_at, created_at) VALUES (?, ?, ?, ?, 'open', ?, ?)",
                    (tid, title.strip(), notes.strip(), prio, due_at.strip(), _now_iso()),
                )
                conn.commit()
                return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (tid,)).fetchone())
            finally:
                conn.close()

    def list_tasks(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if status in {"open", "done"}:
                    rows = conn.execute(
                        "SELECT * FROM tasks WHERE status=? ORDER BY CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, created_at DESC LIMIT ?",
                        (status, limit),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT * FROM tasks ORDER BY status ASC, CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END, created_at DESC LIMIT ?",
                        (limit,),
                    ).fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def complete_task(self, task_id_or_title: str, done: bool = True) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id_or_title,)).fetchone()
                if not row:
                    row = conn.execute("SELECT * FROM tasks WHERE LOWER(title) LIKE ? AND status='open' LIMIT 1", (f"%{task_id_or_title.lower()}%",)).fetchone()
                if not row:
                    return None
                conn.execute(
                    "UPDATE tasks SET status=?, completed_at=? WHERE id=?",
                    ("done" if done else "open", _now_iso() if done else "", row["id"]),
                )
                conn.commit()
                return dict(conn.execute("SELECT * FROM tasks WHERE id=?", (row["id"],)).fetchone())
            finally:
                conn.close()

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM tasks WHERE id=?", (task_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def create_reminder(self, message: str, trigger_at: str, repeat: str = "none") -> dict[str, Any]:
        rid = f"rem_{uuid.uuid4().hex[:8]}"
        rep = repeat.lower() if repeat.lower() in {"none", "hourly", "daily", "weekly"} else "none"
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "INSERT INTO reminders (id, message, trigger_at, repeat, fired, created_at) VALUES (?, ?, ?, ?, 0, ?)",
                    (rid, message.strip(), trigger_at.strip(), rep, _now_iso()),
                )
                conn.commit()
                return dict(conn.execute("SELECT * FROM reminders WHERE id=?", (rid,)).fetchone())
            finally:
                conn.close()

    def list_reminders(self, include_fired: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if include_fired:
                    rows = conn.execute("SELECT * FROM reminders ORDER BY fired ASC, trigger_at ASC").fetchall()
                else:
                    rows = conn.execute("SELECT * FROM reminders WHERE fired=0 ORDER BY trigger_at ASC").fetchall()
                return [dict(r) for r in rows]
            finally:
                conn.close()

    def delete_reminder(self, rem_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM reminders WHERE id=?", (rem_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                conn.close()

    def pop_due_reminders(self) -> list[dict[str, Any]]:
        """Atomically mark due reminders fired (or advance repeating reminders)."""
        now = datetime.now()
        due: list[dict[str, Any]] = []
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM reminders WHERE fired=0").fetchall()
                for row in rows:
                    try:
                        trig = datetime.fromisoformat(row["trigger_at"])
                    except Exception:
                        continue
                    if trig <= now:
                        due.append(dict(row))
                        rep = row["repeat"]
                        if rep == "hourly":
                            nxt = (trig + timedelta(hours=1)).isoformat(timespec="seconds")
                            conn.execute("UPDATE reminders SET trigger_at=? WHERE id=?", (nxt, row["id"]))
                        elif rep == "daily":
                            nxt = (trig + timedelta(days=1)).isoformat(timespec="seconds")
                            conn.execute("UPDATE reminders SET trigger_at=? WHERE id=?", (nxt, row["id"]))
                        elif rep == "weekly":
                            nxt = (trig + timedelta(weeks=1)).isoformat(timespec="seconds")
                            conn.execute("UPDATE reminders SET trigger_at=? WHERE id=?", (nxt, row["id"]))
                        else:
                            conn.execute("UPDATE reminders SET fired=1 WHERE id=?", (row["id"],))
                if due:
                    conn.commit()
            finally:
                conn.close()
        return due

    def build_agenda_context(self) -> str:
        tasks = self.list_tasks(status="open", limit=10)
        rems = self.list_reminders(include_fired=False)[:8]
        parts = []
        if tasks:
            parts.append("OPEN TASKS:\n" + "\n".join(f"• [{t['priority'].upper()}] {t['title']} (id:{t['id']})" + (f" due {t['due_at']}" if t['due_at'] else "") for t in tasks))
        if rems:
            parts.append("UPCOMING REMINDERS:\n" + "\n".join(f"• {r['trigger_at']}: {r['message']} (id:{r['id']})" for r in rems))
        return "\n\n".join(parts)


conversation_store = ConversationStore()
