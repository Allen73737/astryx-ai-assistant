"""Astryx Omega Proactive Sentinel — Background Reminders, Live Telemetry Stream & System Watchdog."""

from __future__ import annotations

import asyncio
import time
from collections import deque
from datetime import datetime
from typing import Any, Callable, Awaitable

import structlog

from config import settings_manager
from conversation_store import conversation_store
from tools import tool_registry

logger = structlog.get_logger(__name__)


class ProactiveSentinel:
    """Monitors reminders and live hardware telemetry, pushing real-time alerts to the HUD."""

    def __init__(self, broadcast_fn: Callable[[dict[str, Any]], Awaitable[None]], voice_engine=None):
        self.broadcast = broadcast_fn
        self.voice_engine = voice_engine
        self._task: asyncio.Task | None = None
        self._running = False
        self._last_alert_ts: dict[str, float] = {}
        self.recent_alerts: deque[dict[str, Any]] = deque(maxlen=40)
        self.latest_telemetry: dict[str, Any] = {}

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._task = asyncio.create_task(self._loop())
        logger.info("sentinel_started")

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def _can_alert(self, key: str, cooldown_s: float = 300.0) -> bool:
        now = time.time()
        if now - self._last_alert_ts.get(key, 0.0) < cooldown_s:
            return False
        self._last_alert_ts[key] = now
        return True

    async def _emit_alert(self, level: str, title: str, message: str, speak: bool = False) -> None:
        alert = {
            "id": f"alt_{int(time.time() * 1000)}",
            "level": level,
            "title": title,
            "message": message,
            "timestamp": datetime.now().isoformat(timespec="seconds"),
        }
        self.recent_alerts.appendleft(alert)
        await self.broadcast({"type": "sentinel_alert", "payload": alert})
        if speak and self.voice_engine and settings_manager.get("tts_enabled", True) and not self.voice_engine.is_speaking:
            asyncio.create_task(self.voice_engine.speak_text(f"{title}. {message}"))

    async def _loop(self) -> None:
        tick = 0
        high_cpu_streak = 0
        while self._running:
            try:
                # 1. Check due reminders every 2 seconds
                due = await asyncio.to_thread(conversation_store.pop_due_reminders)
                for rem in due:
                    await self.broadcast({"type": "reminder_alert", "payload": rem})
                    await self._emit_alert("reminder", "Reminder Due", rem["message"], speak=True)

                # 2. Broadcast live system telemetry every 6 seconds
                if tick % 3 == 0:
                    telem = await asyncio.to_thread(tool_registry.get_telemetry_dict)
                    self.latest_telemetry = telem
                    await self.broadcast({"type": "telemetry", "payload": telem})

                    # Proactive hardware health alerts
                    if settings_manager.get("proactive_sentinel", True):
                        if telem["cpu_percent"] >= 95:
                            high_cpu_streak += 1
                            if high_cpu_streak >= 3 and self._can_alert("high_cpu", 300):
                                await self._emit_alert("warning", "Critical CPU Load", f"CPU pinned at {telem['cpu_percent']}%.")
                        else:
                            high_cpu_streak = 0

                        if telem["ram_percent"] >= 94 and self._can_alert("high_ram", 360):
                            await self._emit_alert("warning", "High Memory Pressure", f"RAM usage is at {telem['ram_percent']}% ({telem['ram_used_gb']} / {telem['ram_total_gb']} GB).")

                        batt = telem.get("battery")
                        if batt and not batt["plugged"] and batt["percent"] <= 15 and self._can_alert("low_batt", 300):
                            await self._emit_alert("critical", "Low Battery", f"Battery down to {batt['percent']}%. Plug in charger.", speak=True)

                        for d in telem.get("disks", []):
                            if d["percent"] >= 96 and self._can_alert(f"disk_{d['mount']}", 1800):
                                await self._emit_alert("warning", "Disk Almost Full", f"Drive {d['mount']} is {d['percent']}% full ({d['used_gb']}/{d['total_gb']} GB).")

                tick += 1
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning("sentinel_tick_error", error=str(e))
            await asyncio.sleep(2.0)
