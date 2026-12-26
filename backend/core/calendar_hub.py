"""Calendar hub — one agenda from Astryx's own calendar plus the user's iCal feeds.

- Local events live in data/calendar.db (calendar_events), with real start/end times.
- Feeds: private iCal URLs from settings.CALENDAR_ICS_URLS (Google, Outlook, Apple…). Parsed
  without extra dependencies: line unfolding, TZID / UTC / all-day times, RRULE + EXDATE expansion.
- Used by the briefing, the CALENDAR tool, and the routine scheduler's "starts in 10 minutes" alerts.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import structlog
from dateutil.rrule import rrulestr

from config import settings
from core.time_parse import parse_when

logger = structlog.get_logger(__name__)

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "calendar.db"
FEED_CACHE_S = 600


class CalendarHub:
    def __init__(self) -> None:
        self._feed_cache: tuple[float, list[dict]] = (0.0, [])
        with sqlite3.connect(DB_PATH) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS calendar_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, title TEXT NOT NULL, start TEXT NOT NULL,
                end TEXT, location TEXT DEFAULT '', notes TEXT DEFAULT '')""")

    # ─── Local events ─────────────────────────────────────────
    def add_event(self, title: str, when: str, duration_min: int = 60, location: str = "") -> str:
        start = parse_when(when)
        if not start:
            return f"I couldn't work out when '{when}' is. Try 'tomorrow at 3pm' or '12 Dec 10:00'."
        end = start + timedelta(minutes=max(5, duration_min))
        with sqlite3.connect(DB_PATH) as c:
            c.execute("INSERT INTO calendar_events (title, start, end, location) VALUES (?, ?, ?, ?)",
                      (title.strip(), start.isoformat(timespec="minutes"), end.isoformat(timespec="minutes"),
                       location.strip()))
        return f"Added '{title.strip()}' on {start:%a %d %b at %H:%M}."

    def delete_event(self, title: str) -> str:
        with sqlite3.connect(DB_PATH) as c:
            row = c.execute("SELECT id, title, start FROM calendar_events WHERE title LIKE ? AND start >= ? "
                            "ORDER BY start LIMIT 1", (f"%{title.strip()}%", datetime.now().isoformat())).fetchone()
            if not row:
                return f"No upcoming event matching '{title}'."
            c.execute("DELETE FROM calendar_events WHERE id=?", (row[0],))
        return f"Removed '{row[1]}' ({datetime.fromisoformat(row[2]):%a %d %b %H:%M})."

    def _local_between(self, start: datetime, end: datetime) -> list[dict]:
        with sqlite3.connect(DB_PATH) as c:
            rows = c.execute("SELECT title, start, end, location FROM calendar_events WHERE start < ? AND "
                             "COALESCE(end, start) >= ?", (end.isoformat(), start.isoformat())).fetchall()
        return [{"title": t, "start": datetime.fromisoformat(s), "end": datetime.fromisoformat(e) if e else None,
                 "all_day": False, "location": loc or "", "source": "Astryx"} for t, s, e, loc in rows]

    # ─── iCal feeds ───────────────────────────────────────────
    @property
    def feed_urls(self) -> list[str]:
        return [u.strip() for u in settings.CALENDAR_ICS_URLS.split(",") if u.strip()]

    async def _feed_events(self) -> list[dict]:
        """Raw VEVENTs from every feed (cached for 10 minutes)."""
        if not self.feed_urls:
            return []
        stamp, cached = self._feed_cache
        if time.monotonic() - stamp < FEED_CACHE_S:
            return cached
        import httpx
        events: list[dict] = []
        async with httpx.AsyncClient(timeout=15, follow_redirects=True) as client:
            for url in self.feed_urls:
                try:
                    r = await client.get(url.replace("webcal://", "https://"))
                    r.raise_for_status()
                    events.extend(_parse_ics(r.text))
                except Exception as e:
                    logger.warning("calendar_feed_failed", url=url[:60], error=str(e))
        self._feed_cache = (time.monotonic(), events)
        return events

    async def events_between(self, start: datetime, end: datetime) -> list[dict]:
        out = self._local_between(start, end)
        for ev in await self._feed_events():
            out.extend(_occurrences(ev, start, end))
        return sorted(out, key=lambda e: (not e["all_day"], e["start"]))

    async def today(self) -> list[dict]:
        now = datetime.now()
        return await self.events_between(now.replace(hour=0, minute=0, second=0, microsecond=0),
                                         now.replace(hour=23, minute=59, second=59))

    async def upcoming(self, days: int = 7) -> list[dict]:
        now = datetime.now()
        return await self.events_between(now, now + timedelta(days=days))

    @staticmethod
    def fmt(ev: dict, with_day: bool = False) -> str:
        when = "all day" if ev["all_day"] else ev["start"].strftime("%H:%M")
        if with_day:
            when = ev["start"].strftime("%a %d %b ") + when
        loc = f" @ {ev['location']}" if ev.get("location") else ""
        return f"{when} — {ev['title']}{loc}"

    async def handle_command(self, data: str) -> str:
        """<CALENDAR>today | upcoming|days | add|title|when|minutes|location | delete|title</CALENDAR>"""
        parts = [p.strip() for p in (data or "today").split("|")]
        action = parts[0].lower()
        if action in ("add", "create", "schedule") and len(parts) >= 3:
            minutes = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 60
            return self.add_event(parts[1], parts[2], minutes, parts[4] if len(parts) > 4 else "")
        if action in ("delete", "remove", "cancel") and len(parts) >= 2:
            return self.delete_event(parts[1])
        if action in ("upcoming", "week", "read", "list"):
            days = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 7
            evs = await self.upcoming(days)
            return "\n".join(self.fmt(e, True) for e in evs) or f"Nothing scheduled in the next {days} days."
        evs = await self.today()
        return "\n".join(self.fmt(e) for e in evs) or "Your calendar is clear today."


# ─── iCal parsing ─────────────────────────────────────────────

def _parse_ics(text: str) -> list[dict]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]          # folded continuation line
        else:
            lines.append(raw)
    events, cur = [], None
    for line in lines:
        if line == "BEGIN:VEVENT":
            cur = {"exdates": []}
        elif line == "END:VEVENT" and cur is not None:
            if cur.get("start"):
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            head, value = line.split(":", 1)
            name, *params = head.split(";")
            p = dict(x.split("=", 1) for x in params if "=" in x)
            if name == "DTSTART":
                cur["start"], cur["all_day"] = _ics_time(value, p)
            elif name == "DTEND":
                cur["end"], _ = _ics_time(value, p)
            elif name == "SUMMARY":
                cur["title"] = _unescape(value)
            elif name == "LOCATION":
                cur["location"] = _unescape(value)
            elif name == "RRULE":
                cur["rrule"] = value
            elif name == "EXDATE":
                cur["exdates"] += [_ics_time(v, p)[0] for v in value.split(",")]
            elif name == "STATUS" and value.upper() == "CANCELLED":
                cur["cancelled"] = True
    return [e for e in events if not e.get("cancelled")]


def _ics_time(value: str, params: dict) -> tuple[datetime, bool]:
    """→ naive local datetime, all_day flag."""
    value = value.strip()
    if params.get("VALUE") == "DATE" or re.fullmatch(r"\d{8}", value):
        return datetime.strptime(value[:8], "%Y%m%d"), True
    dt = datetime.strptime(value[:15], "%Y%m%dT%H%M%S")
    if value.endswith("Z"):
        dt = dt.replace(tzinfo=ZoneInfo("UTC"))
    elif "TZID" in params:
        try:
            dt = dt.replace(tzinfo=ZoneInfo(params["TZID"].strip('"')))
        except Exception:
            pass   # Windows-style TZ names: treat as local
    if dt.tzinfo:
        dt = dt.astimezone().replace(tzinfo=None)
    return dt, False


def _unescape(v: str) -> str:
    return v.replace("\\n", " ").replace("\\,", ",").replace("\\;", ";").replace("\\\\", "\\").strip()


def _occurrences(ev: dict, start: datetime, end: datetime) -> list[dict]:
    s0: datetime = ev["start"]
    dur = (ev.get("end") or s0 + (timedelta(days=1) if ev["all_day"] else timedelta(hours=1))) - s0
    if ev.get("rrule"):
        try:
            rule = rrulestr(ev["rrule"], dtstart=s0, ignoretz=True)
            starts = rule.between(start - dur, end, inc=True)
        except Exception:
            starts = [s0]
        excluded = set(ev["exdates"])
        starts = [s for s in starts if s not in excluded]
    else:
        starts = [s0]
    out = []
    for s in starts:
        e = s + dur
        if s < end and e > start:
            out.append({"title": ev.get("title", "(no title)"), "start": s, "end": e, "all_day": ev["all_day"],
                        "location": ev.get("location", ""), "source": "feed"})
    return out


calendar_hub = CalendarHub()
