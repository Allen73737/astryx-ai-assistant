"""Sentinel — Astryx's situational awareness.

Watches the machine in the background and speaks up before things become a problem:
  · battery running low while unplugged (at 20 %, 10 % and 5 %)
  · system drive nearly full
  · internet connection lost / restored
  · CPU pinned for several minutes (names the process responsible)

Each condition alerts once and re-arms only after it clears, so nothing nags. Alerts show in the
chat, raise a desktop notification and are spoken only when Astryx isn't mid-conversation.

<SENTINEL>report</SENTINEL> returns a full health sweep; <SENTINEL>status</SENTINEL> the watch state.
"""

from __future__ import annotations

import asyncio
import socket
import time
import uuid
from datetime import datetime

import psutil
import structlog

logger = structlog.get_logger(__name__)

TICK_S = 60
BATTERY_LEVELS = (20, 10, 5)
DISK_MIN_FREE_PCT = 5.0
DISK_MIN_FREE_GB = 5.0
CPU_HOT_PCT = 90.0
CPU_HOT_TICKS = 5          # five minutes pinned
NET_DOWN_TICKS = 2


def _online(timeout: float = 2.0) -> bool:
    for host in (("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            with socket.create_connection(host, timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _top_processes(n: int = 5) -> tuple[list[dict], list[dict]]:
    """(by CPU, by memory). CPU needs two samples, so this blocks ~0.5 s — run it in a thread."""
    procs = []
    for p in psutil.process_iter(["pid", "name", "memory_info"]):
        try:
            p.cpu_percent(None)
            procs.append(p)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    time.sleep(0.5)
    rows = []
    cores = psutil.cpu_count() or 1
    for p in procs:
        try:
            rows.append({"name": p.info["name"] or f"pid {p.pid}", "pid": p.pid,
                         "cpu": round(p.cpu_percent(None) / cores, 1),
                         "mem_mb": round((p.info["memory_info"].rss if p.info["memory_info"] else 0) / 2**20)})
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    rows = [r for r in rows if r["name"].lower() not in ("system idle process", "idle")]
    return (sorted(rows, key=lambda r: r["cpu"], reverse=True)[:n],
            sorted(rows, key=lambda r: r["mem_mb"], reverse=True)[:n])


def _system_drive() -> str:
    import os
    return os.environ.get("SystemDrive", "C:") + "\\" if os.name == "nt" else "/"


class Sentinel:
    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._battery_alerted: set[int] = set()
        self._disk_alerted = False
        self._cpu_hot = 0
        self._cpu_alerted = False
        self._net_down = 0
        self._net_alerted = False
        self.online = True               # last connectivity check — live web lookups are skipped when offline
        self.alerts: list[dict] = []     # recent alerts, newest first

    # ─── Lifecycle ────────────────────────────────────────────
    def start(self) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._loop())
            logger.info("sentinel_started")

    def stop(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(30)   # let the backend finish booting first
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error("sentinel_tick_failed", error=str(e))
            await asyncio.sleep(TICK_S)

    # ─── Checks ───────────────────────────────────────────────
    async def _tick(self) -> None:
        bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
        if bat is not None:
            if bat.power_plugged:
                self._battery_alerted.clear()
            else:
                due = [lvl for lvl in BATTERY_LEVELS if bat.percent <= lvl and lvl not in self._battery_alerted]
                if due:
                    self._battery_alerted.update(lvl for lvl in BATTERY_LEVELS if lvl >= min(due))
                    mins = (f" — about {bat.secsleft // 60} minutes left"
                            if bat.secsleft and bat.secsleft > 0 and bat.secsleft != psutil.POWER_TIME_UNLIMITED else "")
                    level = "critical" if bat.percent <= 10 else "warning"
                    await self._alert(level, "Battery low",
                                      f"Battery is at {int(bat.percent)}%{mins}. You may want to plug in.")

        disk = psutil.disk_usage(_system_drive())
        free_gb = disk.free / 2**30
        low_disk = (100 - disk.percent) < DISK_MIN_FREE_PCT or free_gb < DISK_MIN_FREE_GB
        if low_disk and not self._disk_alerted:
            self._disk_alerted = True
            await self._alert("warning", "Disk almost full",
                              f"Only {free_gb:.1f} GB free on {_system_drive()} ({100 - disk.percent:.0f}%).")
        elif not low_disk:
            self._disk_alerted = False

        online = await asyncio.to_thread(_online)
        await self.set_online(online)
        if online:
            if self._net_alerted:
                await self._alert("info", "Back online", "Internet connection restored.")
            self._net_down, self._net_alerted = 0, False
        else:
            self._net_down += 1
            if self._net_down >= NET_DOWN_TICKS and not self._net_alerted:
                self._net_alerted = True
                await self._alert("warning", "Connection lost",
                                  "The internet connection dropped. Cloud models are unavailable, so I'll fall back to local.")

        cpu = await asyncio.to_thread(psutil.cpu_percent, 1)
        self._cpu_hot = self._cpu_hot + 1 if cpu >= CPU_HOT_PCT else 0
        if self._cpu_hot >= CPU_HOT_TICKS and not self._cpu_alerted:
            self._cpu_alerted = True
            by_cpu, _ = await asyncio.to_thread(_top_processes, 1)
            culprit = f" Most of it is {by_cpu[0]['name']} at {by_cpu[0]['cpu']:.0f}%." if by_cpu else ""
            await self._alert("warning", "Sustained CPU load",
                              f"CPU has been above {CPU_HOT_PCT:.0f}% for {CPU_HOT_TICKS} minutes.{culprit}")
        elif self._cpu_hot == 0:
            self._cpu_alerted = False

    async def set_online(self, online: bool) -> None:
        """Record connectivity (from the periodic check, or the LLM client when every cloud call fails)."""
        if online == self.online:
            return
        from api.websockets import ws_manager
        from core.local_runtime import local_runtime
        self.online = online
        logger.info("connectivity_changed", online=online)
        await ws_manager.broadcast_typed("connectivity", {"online": online})
        local_runtime.on_connectivity(online)   # offline → load a local model now; online → release it later

    async def check_now(self) -> bool:
        """An immediate connectivity check (used at startup so offline mode doesn't wait for the first tick)."""
        await self.set_online(await asyncio.to_thread(_online))
        return self.online

    async def _alert(self, level: str, title: str, body: str) -> None:
        from api.websockets import ws_manager
        from core.routines import Routines
        from core.voice_engine import voice_engine
        alert = {"id": uuid.uuid4().hex[:8], "level": level, "title": title, "body": body,
                 "at": datetime.now().isoformat(timespec="seconds")}
        self.alerts = [alert, *self.alerts][:20]
        logger.warning("sentinel_alert", title=title, body=body)
        await ws_manager.broadcast_typed("sentinel_alert", alert)
        await ws_manager.broadcast_typed("routine_fired", {"title": f"Astryx · {title}", "body": body})
        if level != "info" and not Routines._busy():
            await voice_engine.speak(body)

    # ─── Report ───────────────────────────────────────────────
    async def report(self) -> str:
        def gather() -> str:
            vm, sw = psutil.virtual_memory(), psutil.swap_memory()
            cpu = psutil.cpu_percent(interval=0.5)
            freq = psutil.cpu_freq()
            boot = datetime.fromtimestamp(psutil.boot_time())
            up = datetime.now() - boot
            by_cpu, by_mem = _top_processes(5)
            lines = ["### System health",
                     f"- CPU: {cpu:.0f}% across {psutil.cpu_count()} threads"
                     + (f" @ {freq.current / 1000:.2f} GHz" if freq and freq.current else ""),
                     f"- Memory: {vm.percent:.0f}% used ({vm.used / 2**30:.1f} of {vm.total / 2**30:.1f} GB),"
                     f" swap {sw.percent:.0f}%",
                     f"- Uptime: {up.days}d {up.seconds // 3600}h {(up.seconds // 60) % 60}m (since {boot:%d %b %H:%M})"]
            for part in psutil.disk_partitions(all=False):
                try:
                    d = psutil.disk_usage(part.mountpoint)
                    lines.append(f"- Disk {part.mountpoint}: {d.percent:.0f}% used, {d.free / 2**30:.0f} GB free")
                except (PermissionError, OSError):
                    pass
            bat = psutil.sensors_battery() if hasattr(psutil, "sensors_battery") else None
            if bat is not None:
                lines.append(f"- Battery: {bat.percent:.0f}% ({'charging' if bat.power_plugged else 'on battery'})")
            net = psutil.net_io_counters()
            lines.append(f"- Network: {'online' if _online() else 'OFFLINE'}, "
                         f"{net.bytes_sent / 2**30:.2f} GB sent / {net.bytes_recv / 2**30:.2f} GB received since boot")
            lines.append("\n### Heaviest processes")
            lines += [f"- {r['name']} — {r['cpu']:.0f}% CPU" for r in by_cpu if r["cpu"] > 0]
            lines += [f"- {r['name']} — {r['mem_mb']} MB RAM" for r in by_mem]
            verdict = []
            if cpu > 85: verdict.append("CPU is under heavy load")
            if vm.percent > 85: verdict.append("memory is tight")
            if bat is not None and not bat.power_plugged and bat.percent < 25: verdict.append("battery is low")
            lines.append("\n### Verdict\n" + (("Attention: " + ", ".join(verdict) + ".") if verdict
                                               else "All systems nominal."))
            return "\n".join(lines)
        return await asyncio.to_thread(gather)

    def status(self) -> str:
        running = bool(self._task and not self._task.done())
        recent = "; ".join(f"{a['at'][11:16]} {a['title']}" for a in self.alerts[:5]) or "none"
        return f"Sentinel is {'watching' if running else 'offline'}. Recent alerts: {recent}."

    async def handle_command(self, data: str) -> str:
        action = (data or "report").strip().lower()
        if action.startswith("status"):
            return self.status()
        return await self.report()


sentinel = Sentinel()
