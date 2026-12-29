"""Routines — scheduled tasks and reminders that Astryx runs on its own.

  "every weekday at 8am brief me"          → task (the prompt runs through the assistant, spoken)
  "remind me to call mom tomorrow at 6pm"  → reminder (announced + desktop notification)

The same scheduler loop also announces calendar events 10 minutes before they start and lets
long-term memory consolidate after a quiet spell. Nothing fires while Astryx is mid-conversation
or mid-answer; it waits (up to 10 minutes) for a gap.

Storage: data/routines.json
"""

from __future__ import annotations

import asyncio
import json
import re
import os
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

import structlog

from core.owner import owner

from core.time_parse import describe, next_run, parse_schedule

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "routines.json"
TICK_S = 20
MAX_DEFER = timedelta(minutes=10)
EVENT_ALERT_MIN = 10


class Routines:
    def __init__(self) -> None:
        self.items: list[dict] = self._load()
        self._task: asyncio.Task | None = None
        self._alerted_events: set[str] = set()
        self._last_event_check = 0.0

    # ─── Persistence ──────────────────────────────────────────
    def _load(self) -> list[dict]:
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            return []

    def _save(self) -> None:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.items, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STORE)

    # ─── Management ───────────────────────────────────────────
    def add(self, when: str, prompt: str, kind: str = "task", title: str = "") -> str:
        schedule = parse_schedule(when)
        if not schedule:
            return f"I couldn't understand the timing '{when}'. Try 'every weekday at 8am', 'in 20 minutes' or 'tomorrow 9am'."
        nxt = next_run(schedule, datetime.now())
        if not nxt:
            return "That time has already passed."
        kind = "reminder" if kind.lower().startswith("remind") else "task"
        item = {
            "id": uuid.uuid4().hex[:8], "title": (title or prompt)[:80], "prompt": prompt.strip(), "kind": kind,
            "schedule": schedule, "enabled": True, "next_run": nxt.isoformat(timespec="seconds"),
            "last_run": None, "created_at": datetime.now().isoformat(timespec="seconds"),
        }
        self.items.append(item)
        self._save()
        return (f"{'Reminder' if kind == 'reminder' else 'Routine'} set — {describe(schedule)}: "
                f"“{item['title']}”. Next: {nxt:%a %d %b at %H:%M}.")

    def _find(self, ref: str) -> dict | None:
        ref = ref.strip().lower()
        return next((r for r in self.items if r["id"] == ref), None) or \
            next((r for r in self.items if ref and ref in r["title"].lower()), None)

    def delete(self, ref: str) -> str:
        r = self._find(ref)
        if not r:
            return f"No routine matching '{ref}'."
        self.items.remove(r)
        self._save()
        return f"Deleted “{r['title']}”."

    def set_enabled(self, ref: str, enabled: bool) -> str:
        r = self._find(ref)
        if not r:
            return f"No routine matching '{ref}'."
        r["enabled"] = enabled
        if enabled:
            nxt = next_run(r["schedule"], datetime.now())
            r["next_run"] = nxt.isoformat(timespec="seconds") if nxt else None
        self._save()
        return f"{'Resumed' if enabled else 'Paused'} “{r['title']}”."

    def listing(self) -> list[dict]:
        return [{**r, "when": describe(r["schedule"])} for r in sorted(self.items, key=lambda r: r["next_run"] or "~")]

    def describe_all(self) -> str:
        if not self.items:
            return "No routines or reminders set."
        return "\n".join(f"- [{r['id']}] {'⏸ ' if not r['enabled'] else ''}{r['kind']}: “{r['title']}” — {r['when']}"
                         + (f" (next {datetime.fromisoformat(r['next_run']):%a %d %b %H:%M})" if r["next_run"] else "")
                         for r in self.listing())

    async def handle_command(self, data: str) -> str:
        """<ROUTINE>add|when|prompt|task-or-reminder | list | delete|id-or-title | pause|… | resume|…</ROUTINE>"""
        parts = [p.strip() for p in (data or "list").split("|")]
        action = parts[0].lower()
        if action in ("add", "create", "remind", "schedule") and len(parts) >= 3:
            kind = parts[3] if len(parts) > 3 else ("reminder" if action == "remind" else "task")
            return self.add(parts[1], parts[2], kind)
        if action in ("delete", "remove", "cancel") and len(parts) > 1:
            return self.delete(parts[1])
        if action in ("pause", "disable") and len(parts) > 1:
            return self.set_enabled(parts[1], False)
        if action in ("resume", "enable") and len(parts) > 1:
            return self.set_enabled(parts[1], True)
        return self.describe_all()

    # ─── Scheduler ────────────────────────────────────────────
    def start(self) -> None:
        if not self._task:
            self._task = asyncio.create_task(self._loop())
            logger.info("routines_started", count=len(self.items))

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    @staticmethod
    def _busy() -> bool:
        from core.orchestrator import orchestrator
        from core.voice_engine import voice_engine
        task = orchestrator.current_task
        return bool((task and not task.done()) or voice_engine._is_speaking or voice_engine._in_conversation)

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(TICK_S)
                await self._tick()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("routines_tick_failed", error=str(e))

    async def _tick(self) -> None:
        from core.long_term_memory import long_term_memory
        long_term_memory.maybe_flush_idle()

        now = datetime.now()
        due = [r for r in self.items if r["enabled"] and r["next_run"] and datetime.fromisoformat(r["next_run"]) <= now]
        for r in due:
            scheduled = datetime.fromisoformat(r["next_run"])
            if self._busy() and now - scheduled < MAX_DEFER:
                continue   # try again next tick
            await self._fire(r)
            r["last_run"] = now.isoformat(timespec="seconds")
            nxt = next_run(r["schedule"], now)
            if nxt:
                r["next_run"] = nxt.isoformat(timespec="seconds")
            else:
                self.items.remove(r)    # one-off finished
            self._save()

        if time.monotonic() - self._last_event_check > 60:
            self._last_event_check = time.monotonic()
            await self._event_alerts(now)

    async def _fire(self, r: dict) -> None:
        from api.websockets import ws_manager
        from core.voice_engine import voice_engine
        logger.info("routine_fired", id=r["id"], kind=r["kind"], title=r["title"])
        if r["kind"] == "reminder":
            text = f"Reminder, {owner.call}: {r['prompt']}"
            await ws_manager.broadcast_typed("routine_fired", {"title": "Astryx reminder", "body": r["prompt"]})
            await ws_manager.broadcast_typed("chat_response", {
                "id": f"routine-{r['id']}-{time.time()}", "content": f"⏰ {text}", "model": "routines", "done": True})
            await voice_engine.speak(text)
        else:
            await ws_manager.broadcast_typed("routine_fired", {"title": "Astryx routine", "body": r["title"]})
            from core.orchestrator import orchestrator
            asyncio.create_task(orchestrator.handle_message(r["prompt"], spoken=True))

    async def _event_alerts(self, now: datetime) -> None:
        from core.calendar_hub import calendar_hub
        try:
            events = await calendar_hub.events_between(now, now + timedelta(minutes=EVENT_ALERT_MIN + 1))
        except Exception:
            return
        for ev in events:
            if ev["all_day"]:
                continue
            key = f"{ev['title']}|{ev['start'].isoformat()}"
            mins = (ev["start"] - now).total_seconds() / 60
            if key in self._alerted_events or not (0 <= mins <= EVENT_ALERT_MIN):
                continue
            self._alerted_events.add(key)
            from api.websockets import ws_manager
            from core.voice_engine import voice_engine
            text = f"{owner.call_start}, {ev['title']} starts in {max(1, round(mins))} minutes" + \
                   (f", at {ev['location']}." if ev.get("location") else ".")
            await ws_manager.broadcast_typed("routine_fired", {"title": ev["title"], "body": text})
            await ws_manager.broadcast_typed("chat_response", {
                "id": f"event-{key}", "content": f"📅 {text}", "model": "calendar", "done": True})
            if not self._busy():
                await voice_engine.speak(text)


routines = Routines()


# ── Instant reminders: "remind me to call mom tomorrow at 6pm", "remind me in 20 minutes to check the oven" ──
# Handled without the model (works offline, on any model size); anything unclear falls through to the model.
_REMIND_RE = re.compile(r"^\s*(?:hey\s+)?(?:astryx[,\s]+)?(?:please\s+|can you\s+|could you\s+)?"
                        r"(?:remind me|set (?:a |an )?(?:reminder|alarm))\s*(?:for\s+me\s*)?(.+?)[.!?]*\s*$",
                        re.IGNORECASE)
_WHEN_START = re.compile(r"\b(in|at|on|by|tomorrow|tonight|today|this|next|every|each|daily|weekdays?|mornings?|evenings?)\b",
                         re.IGNORECASE)


def try_fast_reminder(message: str) -> str | None:
    m = _REMIND_RE.match(message)
    if not m or re.search(r"\b(protocol|list|delete|cancel|remove|pause|resume)\b", message, re.IGNORECASE):
        return None
    rest = m.group(1).strip()
    # "in 20 minutes to check the oven" / "tomorrow at 6 to call mom"
    lead = re.match(r"^(?:for\s+)?(.+?)\s+(?:to|that|about)\s+(.+)$", rest, re.IGNORECASE)
    if lead and parse_schedule(lead.group(1)):
        return routines.add(lead.group(1), lead.group(2).strip(), "reminder")
    # "to call mom tomorrow at 6pm" — try each place a time phrase could start, earliest first
    body = re.sub(r"^(?:to|that|about)\s+", "", rest, flags=re.IGNORECASE)
    for w in _WHEN_START.finditer(body):
        what, when = body[:w.start()].strip(" ,"), body[w.start():].strip()
        if what and parse_schedule(when):
            return routines.add(when, re.sub(r"\s+(?:to|that)$", "", what), "reminder")
    return None
