"""Home Assistant — real smart-home control (lights, plugs, AC, fans, media, scenes, locks).

Set JARVIS_HA_URL (e.g. http://homeassistant.local:8123) and JARVIS_HA_TOKEN (a long-lived access token from your HA
profile page) in backend/.env. Devices are matched by their friendly names, so the user can say
"turn off the bedroom lights" or "set the living room AC to 24".

  <HOME>list|filter</HOME>  <HOME>on|bedroom lights</HOME>  <HOME>off|fan</HOME>  <HOME>toggle|desk lamp</HOME>
  <HOME>set|living room ac|24</HOME> (temperature, or brightness % for lights)  <HOME>scene|movie night</HOME>
  <HOME>state|front door</HOME>

Locks, alarms, garage doors and covers always ask for approval first (core/approvals.py).
"""

from __future__ import annotations

import difflib
import re
import time

import structlog

logger = structlog.get_logger(__name__)

_CACHE_S = 30


class HomeAssistant:
    def __init__(self) -> None:
        self._states: list[dict] = []
        self._fetched = 0.0

    @property
    def configured(self) -> bool:
        from config import settings
        return bool(settings.HA_URL and settings.HA_TOKEN)

    async def _req(self, method: str, path: str, body: dict | None = None):
        import httpx
        from config import settings
        async with httpx.AsyncClient(timeout=10, headers={"Authorization": f"Bearer {settings.HA_TOKEN}"}) as c:
            r = await c.request(method, settings.HA_URL.rstrip("/") + path, json=body)
            r.raise_for_status()
            return r.json() if r.content else None

    async def states(self, fresh: bool = False) -> list[dict]:
        if fresh or time.time() - self._fetched > _CACHE_S:
            self._states = await self._req("GET", "/api/states")
            self._fetched = time.time()
        return self._states

    async def find(self, name: str, domains: tuple[str, ...] = ()) -> dict | None:
        q = name.strip().lower()
        best, best_s = None, 0.0
        for s in await self.states():
            eid = s["entity_id"]
            if domains and eid.split(".")[0] not in domains:
                continue
            friendly = (s.get("attributes", {}).get("friendly_name") or eid).lower()
            score = 1.0 if q in (friendly, eid) else 0.92 if q in friendly or friendly in q else \
                difflib.SequenceMatcher(None, q, friendly).ratio()
            if score > best_s:
                best, best_s = s, score
        return best if best_s >= 0.6 else None

    @staticmethod
    def _label(s: dict) -> str:
        return s.get("attributes", {}).get("friendly_name") or s["entity_id"]

    async def _service(self, domain: str, service: str, data: dict) -> None:
        await self._req("POST", f"/api/services/{domain}/{service}", data)
        self._fetched = 0   # states changed

    async def handle_command(self, data: str) -> str:
        if not self.configured:
            return ("Home Assistant isn't connected. Add JARVIS_HA_URL and JARVIS_HA_TOKEN (a long-lived access token) to "
                    "backend/.env and restart Astryx.")
        parts = [p.strip() for p in (data or "list").split("|")]
        action, arg = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
        try:
            if action == "list":
                rows = [s for s in await self.states(fresh=True)
                        if s["entity_id"].split(".")[0] in ("light", "switch", "fan", "climate", "media_player", "lock",
                                                            "cover", "scene", "sensor", "binary_sensor", "vacuum")]
                if arg:
                    rows = [s for s in rows if arg.lower() in self._label(s).lower()]
                return "Home devices:\n" + "\n".join(f"- {self._label(s)} ({s['entity_id']}): {s['state']}" for s in rows[:80])
            if action == "scene" and arg:
                ent = await self.find(arg, ("scene", "script"))
                if not ent:
                    return f"No scene called “{arg}”."
                domain = ent["entity_id"].split(".")[0]
                await self._service(domain, "turn_on", {"entity_id": ent["entity_id"]})
                return f"Activated {self._label(ent)}."
            ent = await self.find(arg) if arg else None
            if not ent:
                return f"I couldn't find a device called “{arg}”."
            eid, domain = ent["entity_id"], ent["entity_id"].split(".")[0]
            if domain in ("lock", "cover", "alarm_control_panel") and action != "state":
                from core.approvals import approvals
                if not await approvals.request("HOME", f"{action} {self._label(ent)}",
                                               f"{action.capitalize()} {self._label(ent)} ({domain.replace('_', ' ')})"):
                    return f"The user declined: {action} {self._label(ent)}."
            if action == "state":
                attrs = {k: v for k, v in ent.get("attributes", {}).items()
                         if k in ("temperature", "current_temperature", "brightness", "unit_of_measurement", "battery_level")}
                return f"{self._label(ent)} is {ent['state']}" + (f" {attrs}" if attrs else "") + "."
            if action in ("on", "off", "toggle"):
                if domain == "lock":
                    await self._service("lock", "unlock" if action == "off" else "lock", {"entity_id": eid})
                    return f"{'Unlocked' if action == 'off' else 'Locked'} {self._label(ent)}."
                if domain == "cover":
                    svc = {"on": "open_cover", "off": "close_cover", "toggle": "toggle"}[action]
                    await self._service("cover", svc, {"entity_id": eid})
                    return f"{self._label(ent)}: {svc.replace('_', ' ')}."
                await self._service("homeassistant", f"turn_{action}" if action != "toggle" else "toggle", {"entity_id": eid})
                return f"Turned {self._label(ent)} {action if action != 'toggle' else 'over'}."
            if action == "set" and len(parts) > 2:
                value = float(re.sub(r"[^\d.]", "", parts[2]) or 0)
                if domain == "climate":
                    await self._service("climate", "set_temperature", {"entity_id": eid, "temperature": value})
                    return f"Set {self._label(ent)} to {value:g}°."
                if domain == "light":
                    await self._service("light", "turn_on", {"entity_id": eid, "brightness_pct": int(value)})
                    return f"Set {self._label(ent)} to {int(value)}%."
                if domain == "media_player":
                    await self._service("media_player", "volume_set", {"entity_id": eid, "volume_level": min(value, 100) / 100})
                    return f"Set {self._label(ent)} volume to {int(value)}%."
                if domain == "fan":
                    await self._service("fan", "set_percentage", {"entity_id": eid, "percentage": int(value)})
                    return f"Set {self._label(ent)} to {int(value)}%."
                return f"I can't set a value on {self._label(ent)}."
        except Exception as e:
            logger.warning("home_assistant_failed", error=str(e)[:200])
            return f"Home Assistant error: {e}"
        return "HOME actions: list|filter, on|name, off|name, toggle|name, set|name|value, scene|name, state|name."


home_assistant = HomeAssistant()
