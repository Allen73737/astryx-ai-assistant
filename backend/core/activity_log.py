"""Activity memory — "what was I working on Tuesday afternoon?"

Every SAMPLE_S seconds the foreground window (app + title) is noted; consecutive samples of the same window
merge into one span. Private/incognito windows, the lock screen and Astryx itself are never recorded, idle
periods are skipped, and spans older than RETENTION_DAYS are deleted.

  <ACTIVITY>day|today</ACTIVITY>  <ACTIVITY>day|yesterday</ACTIVITY>  <ACTIVITY>day|2026-11-10</ACTIVITY>
  <ACTIVITY>search|budget spreadsheet</ACTIVITY>   <ACTIVITY>pause</ACTIVITY>  <ACTIVITY>resume</ACTIVITY>

Storage: data/activity.db. Local only — nothing is sent anywhere unless the user asks about it.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import threading
import time
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

DB = Path(__file__).resolve().parent.parent / "data" / "activity.db"
SAMPLE_S = 30
IDLE_S = 300
RETENTION_DAYS = 30
_PRIVATE = re.compile(r"incognito|inprivate|private browsing|- private|password|1password|bitwarden|keepass|"
                      r"lastpass|credential|bank|netbanking", re.IGNORECASE)
_IGNORE_EXE = {"lockapp.exe", "logonui.exe", "electron.exe", "astryx.exe", "jarvis-x.exe", "searchhost.exe",
               "shellexperiencehost.exe", "startmenuexperiencehost.exe", "applicationframehost.exe"}


def _foreground() -> tuple[str, str] | None:
    import psutil
    import win32gui
    import win32process
    hwnd = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd).strip()
    if not hwnd or not title:
        return None
    _, pid = win32process.GetWindowThreadProcessId(hwnd)
    try:
        exe = psutil.Process(pid).name().lower()
    except Exception:
        return None
    if exe in _IGNORE_EXE or title.lower() in ("astryx", "jarvis-x") or _PRIVATE.search(title):
        return None
    return exe, title[:200]


def _idle_seconds() -> float:
    import ctypes

    class LASTINPUTINFO(ctypes.Structure):
        _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
    info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
    ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info))
    return (ctypes.windll.kernel32.GetTickCount() - info.dwTime) / 1000.0


class ActivityLog:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._task: asyncio.Task | None = None
        self.paused = False
        self._current: dict | None = None   # open span: {id, exe, title}
        DB.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.execute("CREATE TABLE IF NOT EXISTS spans (id INTEGER PRIMARY KEY, start REAL, end REAL, exe TEXT, title TEXT)")
            con.execute("CREATE INDEX IF NOT EXISTS idx_spans_start ON spans(start)")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(DB, check_same_thread=False)

    def start(self) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._loop())

    async def _loop(self) -> None:
        with self._lock, self._conn() as con:
            con.execute("DELETE FROM spans WHERE start < ?", (time.time() - RETENTION_DAYS * 86400,))
        while True:
            await asyncio.sleep(SAMPLE_S)
            if self.paused:
                self._current = None
                continue
            try:
                fg = None if _idle_seconds() > IDLE_S else await asyncio.to_thread(_foreground)
                self._sample(fg)
            except Exception as e:
                logger.debug("activity_sample_failed", error=str(e))

    def _sample(self, fg: tuple[str, str] | None) -> None:
        now = time.time()
        with self._lock, self._conn() as con:
            if fg is None:
                self._current = None
                return
            exe, title = fg
            cur = self._current
            if cur and cur["exe"] == exe and cur["title"] == title:
                con.execute("UPDATE spans SET end = ? WHERE id = ?", (now, cur["id"]))
            else:
                rid = con.execute("INSERT INTO spans (start, end, exe, title) VALUES (?, ?, ?, ?)",
                                  (now - SAMPLE_S / 2, now, exe, title)).lastrowid
                self._current = {"id": rid, "exe": exe, "title": title}

    # ─── Queries ──────────────────────────────────────────────
    @staticmethod
    def _parse_day(text: str) -> datetime:
        t = (text or "today").strip().lower()
        today = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        if t in ("today", ""):
            return today
        if t == "yesterday":
            return today - timedelta(days=1)
        days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
        for i, d in enumerate(days):
            if d.startswith(t[:3]):
                back = (today.weekday() - i) % 7 or 7
                return today - timedelta(days=back)
        try:
            return datetime.fromisoformat(t)
        except ValueError:
            return today

    def day_report(self, day_text: str) -> str:
        day = self._parse_day(day_text)
        start, end = day.timestamp(), (day + timedelta(days=1)).timestamp()
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT start, end, exe, title FROM spans WHERE start >= ? AND start < ? ORDER BY start",
                               (start, end)).fetchall()
        if not rows:
            return f"No activity recorded on {day:%A %d %b}" + (" (activity memory is paused)." if self.paused else ".")
        by_app: dict[str, float] = defaultdict(float)
        for s, e, exe, _ in rows:
            by_app[exe.removesuffix(".exe")] += max(e - s, SAMPLE_S)
        # Hourly timeline: the window used most in each hour
        hours: dict[int, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for s, e, exe, title in rows:
            hours[datetime.fromtimestamp(s).hour][f"{exe.removesuffix('.exe')}: {title[:70]}"] += max(e - s, SAMPLE_S)
        top_apps = sorted(by_app.items(), key=lambda kv: -kv[1])[:8]
        lines = [f"Activity on {day:%A %d %b} (active time per app):"]
        lines += [f"- {app}: {secs / 3600:.1f} h" if secs >= 3600 else
                  f"- {app}: {secs / 60:.0f} min" if secs >= 60 else f"- {app}: <1 min" for app, secs in top_apps]
        lines.append("\nHour by hour (main window):")
        lines += [f"- {h:02d}:00 {max(w.items(), key=lambda kv: kv[1])[0]}" for h, w in sorted(hours.items())]
        return "\n".join(lines)

    def search(self, query: str, days: int = 30) -> str:
        with self._lock, self._conn() as con:
            rows = con.execute("SELECT start, end, exe, title FROM spans WHERE title LIKE ? AND start > ? "
                               "ORDER BY start DESC LIMIT 15", (f"%{query}%", time.time() - days * 86400)).fetchall()
        if not rows:
            return f"No windows matching “{query}” in the last {days} days."
        return f"When “{query}” was on screen:\n" + "\n".join(
            f"- {datetime.fromtimestamp(s):%a %d %b %H:%M}–{datetime.fromtimestamp(e):%H:%M} {exe.removesuffix('.exe')}: {t[:90]}"
            for s, e, exe, t in rows)

    async def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "day|today").split("|", 1)]
        action = parts[0].lower()
        arg = parts[1] if len(parts) > 1 else ""
        if action == "pause":
            self.paused = True
            return "Activity memory paused until you say resume (or Astryx restarts)."
        if action == "resume":
            self.paused = False
            return "Activity memory resumed."
        if action == "search" and arg:
            return await asyncio.to_thread(self.search, arg)
        if action == "day":
            return await asyncio.to_thread(self.day_report, arg)
        return await asyncio.to_thread(self.day_report, data)


activity_log = ActivityLog()
