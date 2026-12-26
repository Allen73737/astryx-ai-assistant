"""Telemetry — local record of every tool call (outcome and timing) for the Insights dashboard.

Nothing leaves the machine. Storage: data/telemetry.db (tool_calls table; rows older than 90 days are pruned).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

DB = Path(__file__).resolve().parent.parent / "data" / "telemetry.db"
_lock = threading.Lock()


def _conn() -> sqlite3.Connection:
    DB.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB)
    con.execute("CREATE TABLE IF NOT EXISTS tool_calls (ts REAL, tool TEXT, status TEXT, ms INTEGER)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_tool_calls_ts ON tool_calls(ts)")
    return con


def record(tool: str, status: str, ms: int) -> None:
    try:
        with _lock, _conn() as con:
            con.execute("INSERT INTO tool_calls VALUES (?, ?, ?, ?)", (time.time(), tool, status, ms))
    except sqlite3.Error:
        pass   # telemetry must never break a tool call


def summary(days: int = 7) -> dict:
    since = time.time() - days * 86400
    with _lock, _conn() as con:
        con.execute("DELETE FROM tool_calls WHERE ts < ?", (time.time() - 90 * 86400,))
        rows = con.execute(
            "SELECT tool, COUNT(*), SUM(status = 'done'), SUM(status = 'declined'), AVG(ms), MAX(ms) "
            "FROM tool_calls WHERE ts > ? GROUP BY tool ORDER BY COUNT(*) DESC", (since,)).fetchall()
        daily = con.execute(
            "SELECT date(ts, 'unixepoch', 'localtime') d, COUNT(*), SUM(status = 'done') FROM tool_calls "
            "WHERE ts > ? GROUP BY d ORDER BY d", (since,)).fetchall()
    tools = [{"tool": t, "calls": n, "ok": ok or 0, "declined": dec or 0, "failed": n - (ok or 0) - (dec or 0),
              "avg_ms": int(avg or 0), "max_ms": int(mx or 0)} for t, n, ok, dec, avg, mx in rows]
    total = sum(t["calls"] for t in tools)
    ok = sum(t["ok"] for t in tools)
    return {"days": days, "total": total, "success_rate": round(ok / total, 3) if total else None,
            "tools": tools, "daily": [{"date": d, "calls": n, "ok": o or 0} for d, n, o in daily]}
