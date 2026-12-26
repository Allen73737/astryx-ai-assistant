"""Diary Summarizer Engine for Astryx.

Features:
- Compiles daily interactions into structured personal diary entries
- Sanitizes PII before writing entries to disk
- SQLite storage for daily logs
"""

from __future__ import annotations

import os
import sqlite3
import time
from typing import Dict, List, Optional
import structlog
from core.pii_redactor import pii_redactor

logger = structlog.get_logger(__name__)

DB_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "diary.db")
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)


class DiarySummarizer:
    def __init__(self):
        self._init_db()

    def _init_db(self):
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS diary_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date_str TEXT UNIQUE,
                timestamp REAL,
                summary TEXT,
                tags TEXT
            )
        """)
        conn.commit()
        conn.close()

    def add_entry(self, summary_text: str, tags: str = "general") -> dict:
        """Add or update daily diary summary entry (with automated PII redaction)."""
        date_str = time.strftime("%Y-%m-%d")
        now = time.time()

        # Sanitize sensitive info
        clean_summary = pii_redactor.redact(summary_text)

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            INSERT INTO diary_entries (date_str, timestamp, summary, tags)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(date_str) DO UPDATE SET
                summary = summary || '\n' || excluded.summary,
                timestamp = excluded.timestamp
        """, (date_str, now, clean_summary, tags))
        conn.commit()
        conn.close()

        logger.info("Diary entry saved", date=date_str)
        return {
            "status": "success",
            "date": date_str,
            "entry": clean_summary
        }

    def get_entries(self, limit: int = 10) -> List[dict]:
        """Fetch past diary entries."""
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT date_str, summary, tags, timestamp FROM diary_entries
            ORDER BY timestamp DESC LIMIT ?
        """, (limit,))
        rows = cursor.fetchall()
        conn.close()

        return [
            {"date": r[0], "summary": r[1], "tags": r[2], "timestamp": r[3]}
            for r in rows
        ]


diary_summarizer = DiarySummarizer()
