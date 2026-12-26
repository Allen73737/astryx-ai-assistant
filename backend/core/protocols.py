"""Protocols — named, multi-step macros Astryx runs on command.

  "engage focus protocol"       → runs every step of the 'focus' protocol in order
  <PROTOCOL>run|focus</PROTOCOL>
  <PROTOCOL>create|gym|SYSTEM: open|spotify;;ROUTINE: add|in 1 hour|Stretch and hydrate|reminder</PROTOCOL>

A step is a tool call written as "TAG: content" (any registered tool), or "say: text" to speak a line.
Steps run one after another through the tool registry, so each shows up in the agent timeline.
Built-in protocols can be overridden by saving a user protocol with the same name.

Storage: data/protocols.json
"""

from __future__ import annotations

import json
import os
import re
from datetime import datetime
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "protocols.json"
STEP_SEP = ";;"

BUILTIN: dict[str, dict] = {
    "focus": {
        "description": "Deep-work block: 50-minute timer, then your open to-dos and next event.",
        "steps": ["ROUTINE: add|in 50 minutes|Focus session complete — stand up and take a ten minute break|reminder",
                  "TODO: list", "CALENDAR: upcoming|1"],
    },
    "morning": {
        "description": "Morning boot: personal briefing with weather, agenda, news and markets.",
        "steps": ["BRIEFING: today"],
    },
    "wind-down": {
        "description": "End of day: dim the screen, review tomorrow and what's still open.",
        "steps": ["SYSTEM: brightness|35", "CALENDAR: upcoming|1", "TODO: list", "ROUTINE: list"],
    },
    "diagnostics": {
        "description": "Full system health sweep: CPU, memory, disk, battery, network and heavy processes.",
        "steps": ["SENTINEL: report"],
    },
    "presentation": {
        "description": "Get ready to present: PowerPoint open, screen at full brightness.",
        "steps": ["SYSTEM: open|powerpoint", "SYSTEM: brightness|100"],
    },
    "lockdown": {
        "description": "Lock the workstation immediately.",
        "steps": ["SYSTEM: lock"],
    },
}

# "engage the focus protocol", "initiate wind down protocol", "run diagnostics protocol"
INVOKE_RE = re.compile(
    r"\b(?:engage|initiate|activate|run|execute|start|launch|begin)\s+(?:the\s+)?([a-z0-9][a-z0-9 \-]{0,30}?)\s+protocol\b",
    re.IGNORECASE)


def _key(name: str) -> str:
    return re.sub(r"[\s_]+", "-", name.strip().lower())


class Protocols:
    def __init__(self) -> None:
        self.user: dict[str, dict] = self._load()

    # ─── Persistence ──────────────────────────────────────────
    def _load(self) -> dict[str, dict]:
        try:
            return json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _save(self) -> None:
        STORE.parent.mkdir(parents=True, exist_ok=True)
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.user, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, STORE)

    # ─── Management ───────────────────────────────────────────
    def all(self) -> dict[str, dict]:
        merged = {k: {**v, "builtin": True} for k, v in BUILTIN.items()}
        merged.update({k: {**v, "builtin": False} for k, v in self.user.items()})
        return merged

    def listing(self) -> list[dict]:
        return [{"name": k, **v} for k, v in sorted(self.all().items())]

    def get(self, name: str) -> dict | None:
        return self.all().get(_key(name))

    def save(self, name: str, steps: list[str], description: str = "") -> str:
        key = _key(name)
        steps = [s.strip() for s in steps if s.strip()]
        if not key or not steps:
            return "A protocol needs a name and at least one step."
        bad = [s for s in steps if not self._parse_step(s)]
        if bad:
            return f"I couldn't read these steps: {'; '.join(bad)}. Write each as 'TAG: content' or 'say: text'."
        self.user[key] = {"description": description.strip() or f"{len(steps)}-step custom protocol",
                          "steps": steps, "updated_at": datetime.now().isoformat(timespec="seconds")}
        self._save()
        return f"Protocol “{key}” saved with {len(steps)} step{'s' if len(steps) != 1 else ''}."

    def delete(self, name: str) -> str:
        key = _key(name)
        if key in self.user:
            del self.user[key]
            self._save()
            return f"Protocol “{key}” deleted." + (" The built-in version is active again." if key in BUILTIN else "")
        if key in BUILTIN:
            return f"“{key}” is built in and can't be deleted, but you can override it by saving your own."
        return f"There's no protocol called “{key}”."

    def match_invocation(self, message: str) -> str | None:
        """The protocol a message asks to run, if it names one that exists."""
        m = INVOKE_RE.search(message)
        if not m:
            return None
        key = _key(m.group(1))
        return key if key in self.all() else None

    # ─── Execution ────────────────────────────────────────────
    @staticmethod
    def _parse_step(step: str) -> tuple[str, str] | None:
        from core.tool_registry import tool_registry
        tag, sep, content = step.partition(":")
        tag = tag.strip().upper()
        if not sep or not (tag == "SAY" or tag in tool_registry.tools) or tag == "PROTOCOL":
            return None   # protocols may not call protocols: no recursion
        return tag, content.strip()

    async def run(self, name: str) -> str:
        from core.tool_registry import tool_registry
        from core.voice_engine import voice_engine
        proto = self.get(name)
        if not proto:
            known = ", ".join(sorted(self.all()))
            return f"There's no protocol called “{_key(name)}”. Available: {known}."
        logger.info("protocol_run", name=_key(name), steps=len(proto["steps"]))
        lines = []
        for i, step in enumerate(proto["steps"], 1):
            parsed = self._parse_step(step)
            if not parsed:
                lines.append(f"Step {i} skipped (unreadable): {step}")
                continue
            tag, content = parsed
            if tag == "SAY":
                await voice_engine.speak(content)
                lines.append(f"Step {i} said: {content}")
                continue
            block = await tool_registry._run_one(tag, content)
            lines.append(f"Step {i} {tag}: {block.strip()}")
        return f"Protocol “{_key(name)}” complete.\n" + "\n".join(lines)

    async def handle_command(self, data: str) -> str:
        """<PROTOCOL>run|name | list | create|name|step;;step | delete|name | show|name</PROTOCOL>"""
        parts = [p.strip() for p in (data or "list").split("|")]
        action = parts[0].lower()
        if action in ("run", "engage", "execute", "start") and len(parts) > 1:
            return await self.run(parts[1])
        if action in ("create", "save", "add", "update") and len(parts) >= 3:
            # Steps contain '|' themselves, so everything after the name is the ';;'-separated step list
            return self.save(parts[1], "|".join(parts[2:]).split(STEP_SEP))
        if action in ("delete", "remove") and len(parts) > 1:
            return self.delete(parts[1])
        if action in ("show", "describe") and len(parts) > 1:
            p = self.get(parts[1])
            return json.dumps(p, ensure_ascii=False) if p else f"No protocol called “{_key(parts[1])}”."
        if action not in ("list", "") and len(parts) == 1 and self.get(action):
            return await self.run(action)   # <PROTOCOL>focus</PROTOCOL>
        return "Protocols: " + "; ".join(f"{p['name']} — {p['description']}" for p in self.listing())


protocols = Protocols()
