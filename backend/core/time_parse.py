"""Natural-language times for routines, reminders and calendar events.

parse_when("tomorrow at 9am")        -> datetime (one moment)
parse_schedule("every weekday at 8") -> schedule dict, then next_run(schedule, after) -> datetime

Schedule dicts (JSON-safe, stored in routines.json):
  {"type": "daily",    "time": "08:00", "days": [0..6]}   # Monday = 0
  {"type": "interval", "minutes": 30}
  {"type": "once",     "at": "2026-11-09T09:00:00"}
"""

from __future__ import annotations

import re
from datetime import datetime, timedelta

from dateutil import parser as dtparser

_DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
_DAY_RE = r"(mon|tue|wed|thu|fri|sat|sun)[a-z]*"
_PART_OF_DAY = {"morning": "08:00", "noon": "12:00", "afternoon": "14:00", "evening": "18:00",
                "night": "21:00", "midnight": "00:00", "tonight": "20:00"}


def parse_clock(text: str) -> str | None:
    """'8', '8am', '8:30 pm', '18:30', 'noon' → 'HH:MM'."""
    t = text.lower()
    m = re.search(r"\b(\d{1,2})(?::|\.)(\d{2})\s*(am|pm|a\.m\.|p\.m\.)?", t) or \
        re.search(r"\b(\d{1,2})\s*(am|pm|a\.m\.|p\.m\.|o'?clock)\b", t) or \
        re.search(r"\bat\s+(\d{1,2})\b(?!\s*(?:min|hour|day|week))", t)
    if m:
        groups = m.groups()
        h = int(groups[0])
        mi = int(groups[1]) if len(groups) > 1 and groups[1] and groups[1].isdigit() else 0
        ampm = next((g for g in groups[1:] if g and not g.isdigit()), "")
        if ampm.startswith("p") and h < 12:
            h += 12
        elif ampm.startswith("a") and h == 12:
            h = 0
        elif not ampm.startswith("a") and 1 <= h < 12 and \
                re.search(r"\b(tonight|evening|night|afternoon)\b", t):
            h += 12   # "tonight at 9" is 21:00, not 09:00

        if 0 <= h < 24 and 0 <= mi < 60:
            return f"{h:02d}:{mi:02d}"
    for word, clock in _PART_OF_DAY.items():
        if re.search(rf"\b{word}\b", t):
            return clock
    return None


def _at(day: datetime, clock: str) -> datetime:
    h, m = map(int, clock.split(":"))
    return day.replace(hour=h, minute=m, second=0, microsecond=0)


def parse_when(text: str, now: datetime | None = None) -> datetime | None:
    """One moment in the future from phrases like 'in 20 minutes', 'tomorrow 9am', 'friday at 3pm'."""
    now = now or datetime.now()
    t = text.lower().strip()

    m = re.search(r"\bin\s+(\d+|an?|half an?)\s*(second|sec|minute|min|hour|hr|day|week)s?\b", t)
    if m:
        n_raw = m.group(1)
        n = 0.5 if n_raw.startswith("half") else 1 if n_raw in ("a", "an") else int(n_raw)
        unit = m.group(2)
        delta = {"s": timedelta(seconds=n), "m": timedelta(minutes=n), "h": timedelta(hours=n),
                 "d": timedelta(days=n), "w": timedelta(weeks=n)}[unit[0]]
        if unit.startswith("sec"):
            delta = timedelta(seconds=n)
        return now + delta

    clock = parse_clock(t)
    day = None
    if re.search(r"\bday after tomorrow\b", t):
        day = now + timedelta(days=2)
    elif re.search(r"\btomorrow\b", t):
        day = now + timedelta(days=1)
    elif re.search(r"\b(today|tonight|this (morning|afternoon|evening))\b", t):
        day = now
    else:
        dm = re.search(rf"\b(?:on |next |this )?{_DAY_RE}\b", t)
        if dm:
            target = _DAYS[dm.group(1)]
            ahead = (target - now.weekday()) % 7
            if ahead == 0 and (re.search(r"\bnext\b", t) or (clock and _at(now, clock) <= now)):
                ahead = 7
            day = now + timedelta(days=ahead)

    if day is None:
        # Absolute dates: "10 Nov", "2026-11-10 15:00", "November 10 at 3pm"
        cleaned = re.sub(r"\b(at|on|remind me|to)\b", " ", t)
        try:
            parsed = dtparser.parse(cleaned, fuzzy=True, default=now.replace(second=0, microsecond=0),
                                    dayfirst=True)
            if parsed.date() != now.date() or re.search(r"\d{1,2}[/-]\d{1,2}|\d{4}-\d{2}-\d{2}|"
                                                        r"\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", t):
                if clock:
                    parsed = _at(parsed, clock)
                return parsed if parsed > now else None
        except (ValueError, OverflowError):
            pass
        if not clock:
            return None
        day = now
        if _at(day, clock) <= now:
            day = now + timedelta(days=1)   # "at 7am" said in the evening means tomorrow

    return _at(day, clock or "09:00")


def parse_schedule(text: str, now: datetime | None = None) -> dict | None:
    """'every day at 8am', 'weekdays at 9', 'every monday and thursday at 6pm', 'every 30 minutes',
    or a one-off time ('tomorrow at 9')."""
    t = text.lower().strip()

    m = re.search(r"\bevery\s+(\d+|an?|half an?)?\s*(minute|min|hour|hr)s?\b", t)
    if m:
        n_raw = m.group(1) or "1"
        n = 30 if n_raw.startswith("half") else 1 if n_raw in ("a", "an") else int(n_raw)
        minutes = n * (60 if m.group(2).startswith("h") else 1)
        return {"type": "interval", "minutes": max(1, minutes)}

    recurring = re.search(r"\b(every|each|daily|weekdays?|weekends?|mornings|evenings|nights)\b", t)
    if recurring:
        clock = parse_clock(t) or "09:00"
        if re.search(r"\bweekdays?\b", t):
            days = [0, 1, 2, 3, 4]
        elif re.search(r"\bweekends?\b", t):
            days = [5, 6]
        else:
            days = sorted({_DAYS[d] for d in re.findall(_DAY_RE, t)}) or list(range(7))
        return {"type": "daily", "time": clock, "days": days}

    when = parse_when(t, now)
    if when:
        return {"type": "once", "at": when.isoformat(timespec="seconds")}
    return None


def next_run(schedule: dict, after: datetime) -> datetime | None:
    kind = schedule.get("type")
    if kind == "interval":
        return after + timedelta(minutes=int(schedule.get("minutes", 60)))
    if kind == "once":
        at = datetime.fromisoformat(schedule["at"])
        return at if at > after else None
    if kind == "daily":
        days = schedule.get("days") or list(range(7))
        for ahead in range(8):
            cand = _at(after + timedelta(days=ahead), schedule.get("time", "09:00"))
            if cand > after and cand.weekday() in days:
                return cand
    return None


def describe(schedule: dict) -> str:
    kind = schedule.get("type")
    if kind == "interval":
        mins = schedule["minutes"]
        return f"every {mins // 60} h" if mins % 60 == 0 else f"every {mins} min"
    if kind == "once":
        return datetime.fromisoformat(schedule["at"]).strftime("once, %a %d %b at %H:%M")
    days = schedule.get("days") or list(range(7))
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    label = "daily" if len(days) == 7 else "weekdays" if days == [0, 1, 2, 3, 4] else \
        "weekends" if days == [5, 6] else ", ".join(names[d] for d in days)
    return f"{label} at {schedule.get('time')}"
