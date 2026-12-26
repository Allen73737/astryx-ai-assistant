"""Watch and learn — show Astryx a task once, and it repeats it on command.

  "watch me do this"  →  <LEARN>start|weekly report</LEARN>   …do the task…   <LEARN>stop</LEARN>
  <LEARN>run|weekly report</LEARN>          run|weekly report|old text=>new text   (types something different)
  <LEARN>show|weekly report</LEARN>  list  delete|weekly report

Clicks are remembered as the control they hit ("Save button in Notepad"), not as screen positions, so the task still
works when a window has moved. If a control can't be found, the replay stops and says where.

Recording happens only between start and stop (5 minutes at most), with a banner in the app. Text typed into a
password field is never kept: the replay stops there for the user. Astryx's own window and private or banking
windows are not recorded. Storage: data/macros.json, on this computer only.
"""

from __future__ import annotations

import asyncio
import json
import os
import queue
import re
import threading
import time
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "macros.json"
MAX_RECORD_S = 300
MAX_STEPS = 200
_MODS = {"ctrl": "ctrl", "ctrl_l": "ctrl", "ctrl_r": "ctrl", "alt": "alt", "alt_l": "alt", "alt_gr": "", "alt_r": "alt",
         "cmd": "win", "cmd_l": "win", "cmd_r": "win", "shift": "shift", "shift_l": "shift", "shift_r": "shift"}
_NAMED = {"enter": "enter", "tab": "tab", "esc": "esc", "backspace": "backspace", "delete": "delete", "up": "up", "down": "down",
          "left": "left", "right": "right", "home": "home", "end": "end", "page_up": "pageup", "page_down": "pagedown",
          "insert": "insert", **{f"f{i}": f"f{i}" for i in range(1, 13)}}


def _slug(name: str) -> str:
    return re.sub(r"\s+", " ", name.strip().lower())


def step_text(s: dict) -> str:
    where = f" in {s['win']['title'][:40]}" if s.get("win") else ""
    if s["do"] == "click":
        return f"{'Double-click' if s['kind'] == 'double' else 'Right-click' if s['kind'] == 'right' else 'Click'} " \
               f"“{s['el']['name'] or s['el']['type']}”{where}"
    return {"type": lambda: f"Type “{s['text'][:60]}”{where}", "keys": lambda: f"Press {s['keys']}{where}",
            "secret": lambda: f"(You type the password{where})"}[s["do"]]()


def merge(events: list[dict]) -> list[dict]:
    """Raw events → steps: letters become text, backspaces correct it, two quick clicks become a double-click."""
    steps: list[dict] = []
    for e in events:
        last = steps[-1] if steps else None
        same = last and last.get("win", {}).get("exe") == e["win"]["exe"]
        if e["do"] == "char":
            if same and last["do"] == "type":
                last["text"] += e["text"]
            else:
                steps.append({"do": "type", "text": e["text"], "win": e["win"]})
        elif e["do"] == "secret":
            if not (last and last["do"] == "secret"):
                steps.append({"do": "secret", "win": e["win"]})
        elif e["do"] == "keys" and e["keys"] == "backspace" and same and last["do"] == "type" and last["text"]:
            last["text"] = last["text"][:-1]
            if not last["text"]:
                steps.pop()
        elif e["do"] == "click" and e["kind"] == "click" and same and last["do"] == "click" and last["kind"] == "click" \
                and e["at"] - last["at"] < 0.5 and last["pos"] == e["pos"]:
            last["kind"] = "double"
        else:
            steps.append(dict(e))
    return steps


class Macros:
    def __init__(self, store: Path = STORE) -> None:
        self.store = store
        try:
            self.saved: dict[str, dict] = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.saved = {}
        self.recording: str = ""
        self._events: list[dict] = []
        self._raw: queue.Queue = queue.Queue()
        self._listeners: list = []
        self._worker: threading.Thread | None = None
        self._held: set[str] = set()
        self._timeout: asyncio.Task | None = None

    def _save(self) -> None:
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.saved, indent=1, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.store)

    # ─── Recording ────────────────────────────────────────────
    async def start(self, name: str) -> str:
        if self.recording:
            return f"Already recording “{self.recording}”. Say “stop watching” when you're done."
        name = _slug(name) or f"task {len(self.saved) + 1}"
        from pynput import keyboard, mouse
        self._events, self._held, self._raw = [], set(), queue.Queue()
        self.recording = name
        self._worker = threading.Thread(target=self._resolve, args=(self._raw,), daemon=True)
        self._worker.start()
        # The hooks only queue: Windows drops a hook that is slow to return
        self._listeners = [
            mouse.Listener(on_click=lambda x, y, b, down: self._raw.put(("click", x, y, b.name, time.time())) if down else None),
            keyboard.Listener(on_press=lambda k: self._raw.put(("down", k)), on_release=lambda k: self._raw.put(("up", k)))]
        for listener in self._listeners:
            listener.start()
        self._timeout = asyncio.create_task(self._auto_stop())
        await self._broadcast()
        return (f"I'm watching. Do the task now, then say “stop watching”. I'll save it as “{name}”. "
                "Passwords are never recorded.")

    async def _auto_stop(self) -> None:
        await asyncio.sleep(MAX_RECORD_S)
        self._timeout = None
        from core.triggers import Triggers
        await Triggers._tell(await self.stop())

    def _resolve(self, raw: queue.Queue) -> None:
        """Turns raw input into events, asking Windows which control was hit. Own thread, own accessibility client."""
        import comtypes
        import win32con
        import win32gui
        from core import desktop_agent as desk
        comtypes.CoInitializeEx(0)
        while (item := raw.get()) is not None:
            try:
                if item[0] == "up":
                    self._held.discard(_MODS.get(getattr(item[1], "name", ""), ""))
                    continue
                if item[0] == "click":
                    _, x, y, button, at = item
                    hwnd = win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), win32con.GA_ROOT)
                else:
                    hwnd = win32gui.GetForegroundWindow()
                exe, title = desk.exe_of(hwnd), desk.title_of(hwnd)
                name = getattr(item[1], "name", "") if item[0] == "down" else ""
                if name in _MODS:
                    self._held.add(_MODS[name])
                    continue
                if desk.off_limits(exe, title or "untitled") or len(self._events) >= MAX_STEPS * 10:
                    continue
                win = {"exe": exe, "title": title}
                if item[0] == "click":
                    el = desk.element_at(x, y) or {"name": "", "type": "other", "aid": "", "rect": (x, y, x, y), "password": False}
                    self._events.append({"do": "click", "kind": "right" if button == "right" else "click", "win": win, "at": at,
                                         "pos": [x, y], "el": {k: el[k] for k in ("name", "type", "aid")}})
                    continue
                self._key(item[1], name, win, desk)
            except Exception as e:
                logger.debug("macro_event_failed", error=str(e)[:120])

    def _key(self, key, name: str, win: dict, desk) -> None:
        char = " " if name == "space" else getattr(key, "char", None)
        mods = [m for m in ("ctrl", "alt", "shift", "win") if m in self._held]
        if set(mods) & {"ctrl", "alt", "win"}:
            vk = getattr(key, "vk", 0) or 0     # with Ctrl held, `char` is a control code
            base = _NAMED.get(name) or (chr(vk).lower() if 48 <= vk <= 90 else char if char and char.isprintable() else "")
            if base:
                self._events.append({"do": "keys", "keys": "+".join([*mods, base]), "win": win})
        elif char and char.isprintable():
            focus = desk.focused()
            if focus and focus["password"]:
                self._events.append({"do": "secret", "win": win})
            else:
                self._events.append({"do": "char", "text": char, "win": win})
        elif name in _NAMED:
            self._events.append({"do": "keys", "keys": "+".join([m for m in mods if m == "shift"] + [_NAMED[name]]), "win": win})

    async def stop(self) -> str:
        if not self.recording:
            return "I'm not recording anything."
        name, self.recording = self.recording, ""
        for listener in self._listeners:
            listener.stop()
        self._raw.put(None)
        await asyncio.to_thread(self._worker.join, 5)
        if self._timeout:
            self._timeout.cancel()
            self._timeout = None
        steps = merge(self._events)[:MAX_STEPS]
        self._events = []
        await self._broadcast()
        if not steps:
            return "I didn't see any clicks or typing, so nothing was saved."
        self.saved[name] = {"steps": steps, "created": time.time()}
        self._save()
        await self._broadcast()
        return f"Got it: “{name}”, {len(steps)} steps. Say “do {name}” to run it.\n" + self.show(name)

    # ─── Replaying ────────────────────────────────────────────
    def find(self, ref: str) -> str:
        ref = _slug(ref)
        return ref if ref in self.saved else next((n for n in self.saved if ref and (ref in n or n in ref)), "")

    def show(self, name: str) -> str:
        return "\n".join(f"{i}. {step_text(s)}" for i, s in enumerate(self.saved[name]["steps"], 1))

    def _window(self, win: dict) -> int:
        """The window the step happened in: same program, most similar title (titles change with the document)."""
        from difflib import SequenceMatcher
        from core.desktop_agent import off_limits, open_windows
        same = [(SequenceMatcher(None, t, win["title"]).ratio(), h) for h, e, t in open_windows()
                if e == win["exe"] and not off_limits(e, t)]
        return max(same)[1] if same else 0

    def _do(self, s: dict) -> str:
        """Runs one step on the UI thread; returns a problem, or ''."""
        import win32gui
        from core import desktop_agent as desk
        desk._dpi_aware()
        deadline = time.time() + 8
        while not (hwnd := self._window(s["win"])) and time.time() < deadline:
            time.sleep(0.4)
        if not hwnd:
            return f"the {s['win']['exe'].removesuffix('.exe')} window isn't open"
        # A menu that is open belongs to the same program; bringing the main window forward would close it
        front = win32gui.GetForegroundWindow()
        if desk.exe_of(front) == s["win"]["exe"]:
            hwnd = front
        elif not desk.bring_forward(hwnd):
            return "Windows wouldn't bring that window to the front"
        if s["do"] == "type":
            desk.type_text(s["text"], hwnd)
        elif s["do"] == "keys":
            desk.press(s["keys"])
        else:
            want = s["el"]
            while True:
                here = desk.controls(hwnd, limit=600)
                match = [e for e in here if want["aid"] and (e["aid"], e["type"]) == (want["aid"], want["type"])] or \
                        [e for e in here if want["name"] and (e["name"], e["type"]) == (want["name"], want["type"])]
                if match or time.time() > deadline:
                    break
                time.sleep(0.4)
            if not match:
                return f"I can't find “{want['name'] or want['type']}”"
            x1, y1, x2, y2 = match[0]["rect"]
            desk.click_at((x1 + x2) // 2, (y1 + y2) // 2, hwnd, s["kind"])
        time.sleep(0.5)
        return ""

    async def run(self, name: str, swap: str = "") -> str:
        """Approved in core/approvals.py before it gets here."""
        from core.desktop_agent import on_ui
        key = self.find(name)
        if not key:
            return f"Error: I haven't learned “{name}”. Known: {', '.join(self.saved) or 'nothing yet'}."
        if self.recording:
            return "Error: still recording; stop watching first."
        old, _, new = swap.partition("=>")
        steps = self.saved[key]["steps"]
        for i, s in enumerate(steps, 1):
            if s["do"] == "secret":
                return f"Stopped at step {i} of {len(steps)}: a password is needed there. Type it yourself and finish the rest by hand."
            if s["do"] == "type" and old.strip() and old.strip() in s["text"]:
                s = {**s, "text": s["text"].replace(old.strip(), new.strip())}
            try:
                problem = await on_ui(self._do, s)
            except Exception as e:
                problem = str(e)
            if problem:
                return f"Error: stopped at step {i} of {len(steps)} ({step_text(s)}): {problem}."
        return f"Ran “{key}”: all {len(steps)} steps done."

    def listing(self) -> list[dict]:
        return [{"name": n, "steps": [step_text(s) for s in m["steps"]]} for n, m in self.saved.items()]

    async def _broadcast(self) -> None:
        from api.websockets import ws_manager
        await ws_manager.broadcast_typed("macro_status", {"recording": self.recording})

    async def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "list").split("|", 2)]
        action, arg = parts[0].lower(), parts[1] if len(parts) > 1 else ""
        if action in ("start", "watch", "record"):
            return await self.start(arg)
        if action in ("stop", "finish"):
            return await self.stop()
        if action in ("run", "replay", "do"):
            return await self.run(arg, parts[2] if len(parts) > 2 else "")
        if action == "show" and self.find(arg):
            return self.show(self.find(arg))
        if action in ("delete", "forget"):
            key = self.find(arg)
            if not key:
                return f"Error: nothing learned called “{arg}”."
            del self.saved[key]
            self._save()
            return f"Forgot “{key}”."
        return "Learned tasks:\n" + "\n".join(f"- {n} ({len(m['steps'])} steps)" for n, m in self.saved.items()) \
            if self.saved else "I haven't been shown any tasks yet."


macros = Macros()
