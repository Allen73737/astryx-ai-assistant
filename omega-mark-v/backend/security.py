"""Astryx Omega Security & Audit Layer — Thread-safe logging, secret masking, and keyring vault."""

from __future__ import annotations

import datetime
import json
import re
import threading
from pathlib import Path
from typing import Any

import keyring
import structlog

from config import AUDIT_LOG_FILE, MEMORY_DIR

logger = structlog.get_logger(__name__)

_SECRET_PATTERNS = [
    re.compile(r"(gsk_[A-Za-z0-9]{12,})"),
    re.compile(r"(sk-[A-Za-z0-9_\-]{16,})"),
    re.compile(r"(ghp_[A-Za-z0-9]{20,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9_\-\.]{16,})", re.IGNORECASE),
]
_SENSITIVE_ARG_KEYS = {"password", "secret", "token", "api_key", "apikey", "authorization", "key", "value"}
_SECRET_INDEX_FILE = MEMORY_DIR / "secret_index.json"


def redact_secrets(value: Any) -> Any:
    """Recursively mask API keys, passwords, and tokens before persisting to logs."""
    if isinstance(value, str):
        out = value
        for pat in _SECRET_PATTERNS:
            out = pat.sub("[REDACTED]", out)
        return out
    if isinstance(value, dict):
        return {
            k: ("[REDACTED]" if str(k).lower() in _SENSITIVE_ARG_KEYS else redact_secrets(v))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [redact_secrets(v) for v in value]
    return value


class SecurityManager:
    def __init__(self, log_path: Path = AUDIT_LOG_FILE):
        self.log_path = log_path
        self._lock = threading.RLock()

    def log_action(self, tool_name: str, args: dict[str, Any], result: str, duration_ms: int = 0, status: str = "ok") -> None:
        """Append a sanitized, timestamped record to the local audit log."""
        entry = {
            "timestamp": datetime.datetime.now().isoformat(timespec="seconds"),
            "action": tool_name,
            "status": status,
            "duration_ms": duration_ms,
            "args": redact_secrets(args or {}),
            "result": redact_secrets(str(result))[:600],
        }
        try:
            with self._lock:
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            logger.error("audit_log_error", error=str(e))

    def get_recent_logs(self, limit: int = 60) -> list[dict[str, Any]]:
        """Read the most recent audit log entries newest-first."""
        with self._lock:
            if not self.log_path.exists():
                return []
            try:
                lines = self.log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                entries = []
                for line in lines[-limit:]:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        entries.append(json.loads(line))
                    except json.JSONDecodeError:
                        continue
                entries.reverse()
                return entries
            except Exception as e:
                logger.error("audit_read_error", error=str(e))
                return []

    def clear_logs(self) -> None:
        with self._lock:
            if self.log_path.exists():
                self.log_path.write_text("", encoding="utf-8")

    # ── OS Keyring Vault ──
    def _load_secret_index(self) -> list[dict[str, str]]:
        if not _SECRET_INDEX_FILE.exists():
            return []
        try:
            return json.loads(_SECRET_INDEX_FILE.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save_secret_index(self, items: list[dict[str, str]]) -> None:
        _SECRET_INDEX_FILE.write_text(json.dumps(items, indent=2), encoding="utf-8")

    def store_secret(self, service: str, username: str, password: str) -> str:
        try:
            with self._lock:
                keyring.set_password(service, username, password)
                idx = [i for i in self._load_secret_index() if not (i["service"] == service and i["username"] == username)]
                idx.append({"service": service, "username": username, "updated_at": datetime.datetime.now().isoformat(timespec="seconds")})
                self._save_secret_index(idx)
            return f"Stored secret securely in Windows Credential Vault for {username}@{service}."
        except Exception as e:
            return f"Failed to store secret: {e}"

    def get_secret(self, service: str, username: str) -> str:
        try:
            val = keyring.get_password(service, username)
            return val if val else f"No secret found for {username}@{service}."
        except Exception as e:
            return f"Failed to get secret: {e}"

    def delete_secret(self, service: str, username: str) -> str:
        try:
            with self._lock:
                keyring.delete_password(service, username)
                idx = [i for i in self._load_secret_index() if not (i["service"] == service and i["username"] == username)]
                self._save_secret_index(idx)
            return f"Deleted secret for {username}@{service}."
        except Exception as e:
            return f"Failed to delete secret: {e}"

    def list_secrets(self) -> list[dict[str, str]]:
        with self._lock:
            return self._load_secret_index()


security_manager = SecurityManager()
