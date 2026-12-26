"""Dictation History Manager — Persistent local transcription log for Astryx.

Stores past hold-to-dictate transcriptions in local JSON storage with search and clear capability.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from typing import Any, Dict, List, Optional
import structlog

logger = structlog.get_logger(__name__)

HISTORY_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "dictation_history.json")
os.makedirs(os.path.dirname(HISTORY_PATH), exist_ok=True)


class DictationHistoryManager:
    def __init__(self, max_entries: int = 500):
        self.max_entries = max_entries
        self._entries: List[Dict[str, Any]] = self._load()

    def add_entry(self, text: str, duration: float = 0.0) -> Dict[str, Any]:
        """Record dictation entry to file."""
        if not text.strip():
            return {}

        entry = {
            "id": uuid.uuid4().hex,
            "text": text.strip(),
            "timestamp": time.time(),
            "duration": round(duration, 1)
        }

        self._entries.insert(0, entry)
        if len(self._entries) > self.max_entries:
            self._entries = self._entries[:self.max_entries]

        self._save()
        logger.info("Dictation saved to history", entry_id=entry["id"], text_len=len(text))
        return entry

    def get_history(self, limit: int = 50) -> List[Dict[str, Any]]:
        """Return history entries, newest first."""
        return self._entries[:limit]

    def clear_history(self):
        """Clear all entries."""
        self._entries.clear()
        self._save()

    def _load(self) -> List[Dict[str, Any]]:
        try:
            if os.path.exists(HISTORY_PATH):
                with open(HISTORY_PATH, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception as err:
            logger.debug("Failed loading dictation history", error=str(err))
        return []

    def _save(self):
        try:
            with open(HISTORY_PATH, "w", encoding="utf-8") as f:
                json.dump(self._entries, f, indent=2, ensure_ascii=False)
        except Exception as err:
            logger.error("Failed saving dictation history", error=str(err))


dictation_history = DictationHistoryManager()
