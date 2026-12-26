"""Desktop agent — Astryx operates any Windows program: sees its controls, clicks, types, presses keys.

  <DESKTOP>windows</DESKTOP>            open windows
  <DESKTOP>look|Excel</DESKTOP>         bring a window forward and number its controls
  <DESKTOP>click|12</DESKTOP>  double|12  right|12   type|7|hello   type|0|text at the cursor
  <DESKTOP>keys|ctrl+s</DESKTOP>  scroll|down  read  wait|3

Controls are read through Windows' accessibility interface (the one screen readers use), so the numbers are real
buttons and fields, not guesses from a picture.

Safety: anything that sends, deletes, installs, pays or discards, unnamed buttons, password fields, terminals and
Windows-key shortcuts wait for approval. Astryx's own window (where approvals are given), security prompts,
password managers and banking windows are off limits. Input goes only to the window it was meant for. Pushing the
mouse into the top-left corner of the screen stops everything.
"""

from __future__ import annotations

import asyncio
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import structlog

from core.activity_log import _PRIVATE
from core.context import request_id

logger = structlog.get_logger(__name__)

MAX_ELEMENTS = 140
_OWN_EXE = {"electron.exe", "astryx.exe", "jarvis-x.exe"}
_FORBIDDEN_EXE = {"consent.exe", "credentialuibroker.exe", "logonui.exe", "lockapp.exe", "securityhealthsystray.exe",
                  "securityhealthhost.exe", "sechealthui.exe", "keepass.exe", "keepassxc.exe", "1password.exe",
                  "bitwarden.exe", "lastpass.exe"}
_TERMINALS = {"cmd.exe", "powershell.exe", "pwsh.exe", "windowsterminal.exe", "conhost.exe", "openconsole.exe",
              "wsl.exe", "mintty.exe", "regedit.exe", "mmc.exe"}
_MESSENGERS = {"whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "discord.exe", "slack.exe", "teams.exe",
               "ms-teams.exe", "outlook.exe", "olk.exe", "thunderbird.exe", "signal.exe", "messenger.exe", "skype.exe"}
_BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
_RISKY_LABEL = re.compile(r"\b(uninstall|install|format|reset|erase|wipe|don.?t save|discard|empty|overwrite|replace|allow|"
                          r"run|shut ?down|restart|sign ?out|call|order|yes|i agree|accept)\b", re.IGNORECASE)
_SHELL_TITLES = {"run", "task manager", "registry editor", "user account control", "windows security"}
_RISKY_KEYS = {"delete", "del"}

CONTROL_TYPES = {50000: "button", 50001: "calendar", 50002: "checkbox", 50003: "combobox", 50004: "edit", 50005: "link",
                 50006: "image", 50007: "listitem", 50008: "list", 50009: "menu", 50010: "menubar", 50011: "menuitem",
                 50013: "radio", 50015: "slider", 50016: "spinner", 50018: "tab", 50019: "tabitem", 50020: "text",
                 50021: "toolbar", 50024: "treeitem", 50025: "custom", 50029: "dataitem", 50030: "document",
                 50031: "splitbutton", 50035: "headeritem"}
_ACTIONABLE = {"button", "checkbox", "combobox", "edit", "link", "listitem", "menuitem", "radio", "slider", "spinner",
               "tabitem", "treeitem", "dataitem", "document", "splitbutton"}

# Accessibility objects belong to the thread that made them: everything runs on this one
_ui = ThreadPoolExecutor(max_workers=1, thread_name_prefix="desktop-ui")


async def on_ui(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(_ui, fn, *args)


# ── Windows ──
def exe_of(hwnd: int) -> str:
    import psutil
    import win32process
    try:
        return psutil.Process(win32process.GetWindowThreadProcessId(hwnd)[1]).name().lower()
    except Exception:
        return ""


def title_of(hwnd: int) -> str:
    import win32gui
    return win32gui.GetWindowText(hwnd).strip()


def open_windows() -> list[tuple[int, str, str]]:
    """(handle, exe, title), front-most first."""
    import ctypes
    import win32gui
    found = []

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and title_of(hwnd):
            cloaked = ctypes.c_int(0)     # suspended Store apps are "visible" but not on screen
            ctypes.windll.dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
            if not cloaked.value and title_of(hwnd) != "Program Manager":
                found.append((hwnd, exe_of(hwnd), title_of(hwnd)))
        return True
    win32gui.EnumWindows(cb, None)
    return found


def off_limits(exe: str, title: str) -> str:
    """Why Astryx must not touch this window ('' if it may)."""
    if exe in _OWN_EXE or title.strip().lower() in ("astryx", "jarvis-x"):
        return "that is Astryx's own window"
    if exe in _FORBIDDEN_EXE or not exe or _PRIVATE.search(title) or title.strip().lower() in ("user account control", "windows security"):
        return "that window is private or security-related, so I leave it to you"
    return ""


def bring_forward(hwnd: int) -> bool:
    import ctypes
    import win32con
    import win32gui
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    for attempt in range(4):
        if win32gui.GetForegroundWindow() == hwnd:
            return True
        if attempt:   # Windows only lets the last-active program change the front window; a key event counts
            ctypes.windll.user32.keybd_event(0x87, 0, 0, 0)      # F24: exists, does nothing
            ctypes.windll.user32.keybd_event(0x87, 0, 2, 0)
        try:
            win32gui.SetForegroundWindow(hwnd)
        except Exception:
            pass
        time.sleep(0.15)
    return win32gui.GetForegroundWindow() == hwnd


# ── Accessibility ──
_local = threading.local()    # accessibility clients can't be shared between threads


def uia():
    if not hasattr(_local, "uia"):
        from pywinauto.uia_defines import IUIA
        import comtypes
        import comtypes.client
        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass     # this thread already is
        lib = IUIA().UIA_dll
        _local.uia = SimpleNamespace(UIA_dll=lib, iuia=comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=lib.IUIAutomation))
    return _local.uia


def _describe(el, cached: bool = True) -> dict:
    get = "Cached" if cached else "Current"
    r = getattr(el, f"{get}BoundingRectangle")
    return {"name": re.sub(r"\s+", " ", getattr(el, f"{get}Name") or "").strip()[:120],
            "type": CONTROL_TYPES.get(getattr(el, f"{get}ControlType"), "other"),
            "aid": getattr(el, f"{get}AutomationId") or "", "rect": (r.left, r.top, r.right, r.bottom),
            "password": bool(getattr(el, f"{get}IsPassword"))}


def controls(hwnd: int, limit: int = MAX_ELEMENTS) -> list[dict]:
    """Usable controls of a window, in reading order of the accessibility tree."""
    u = uia()
    lib = u.UIA_dll
    cache = u.iuia.CreateCacheRequest()
    for prop in (lib.UIA_NamePropertyId, lib.UIA_ControlTypePropertyId, lib.UIA_BoundingRectanglePropertyId,
                 lib.UIA_AutomationIdPropertyId, lib.UIA_IsPasswordPropertyId, lib.UIA_IsEnabledPropertyId,
                 lib.UIA_IsOffscreenPropertyId, lib.UIA_ValueValuePropertyId):
        cache.AddProperty(prop)
    root = u.iuia.ElementFromHandle(hwnd)
    want = u.iuia.CreatePropertyCondition(lib.UIA_IsOffscreenPropertyId, False)
    found = root.FindAllBuildCache(lib.TreeScope_Descendants, want, cache)
    out = []
    for i in range(found.Length):
        el = found.GetElement(i)
        d = _describe(el)
        x1, y1, x2, y2 = d["rect"]
        if d["type"] not in _ACTIONABLE or x2 - x1 < 4 or y2 - y1 < 4 or not el.CachedIsEnabled:
            continue
        value = "" if d["password"] else str(el.GetCachedPropertyValue(lib.UIA_ValueValuePropertyId) or "")
        d["value"] = re.sub(r"\s+", " ", value).strip()[:80]
        out.append(d)
        if len(out) >= limit:
            break
    return out


def element_at(x: int, y: int) -> dict | None:
    from ctypes.wintypes import POINT
    try:
        return _describe(uia().iuia.ElementFromPoint(POINT(x, y)), cached=False)
    except Exception:
        return None


def focused() -> dict | None:
    try:
        return _describe(uia().iuia.GetFocusedElement(), cached=False)
    except Exception:
        return None


def window_text(hwnd: int, limit: int = 6000) -> str:
    u = uia()
    lib = u.UIA_dll
    root = u.iuia.ElementFromHandle(hwnd)
    texts: list[str] = []
    for control in (lib.UIA_DocumentControlTypeId, lib.UIA_EditControlTypeId):
        found = root.FindAll(lib.TreeScope_Descendants, u.iuia.CreatePropertyCondition(lib.UIA_ControlTypePropertyId, control))
        for i in range(min(found.Length, 5)):
            el = found.GetElement(i)
            if el.CurrentIsPassword:
                continue
            pattern = el.GetCurrentPattern(lib.UIA_TextPatternId)
            if pattern:
                texts.append(pattern.QueryInterface(lib.IUIAutomationTextPattern).DocumentRange.GetText(limit).strip())
    if not any(texts):
        found = root.FindAll(lib.TreeScope_Descendants,
                             u.iuia.CreatePropertyCondition(lib.UIA_ControlTypePropertyId, lib.UIA_TextControlTypeId))
        texts = [found.GetElement(i).CurrentName or "" for i in range(min(found.Length, 300))]
    return "\n".join(t for t in texts if t)[:limit]


# ── Input ──
_KEY_NAMES = {"ctrl": "ctrl", "control": "ctrl", "alt": "alt", "shift": "shift", "win": "cmd", "windows": "cmd", "enter": "enter",
              "return": "enter", "tab": "tab", "esc": "esc", "escape": "esc", "space": "space", "backspace": "backspace",
              "delete": "delete", "del": "delete", "up": "up", "down": "down", "left": "left", "right": "right",
              "home": "home", "end": "end", "pageup": "page_up", "pagedown": "page_down", "insert": "insert",
              **{f"f{i}": f"f{i}" for i in range(1, 13)}}


def parse_keys(combo: str) -> list | None:
    from pynput.keyboard import Key, KeyCode
    keys = []
    for name in re.split(r"\s*\+\s*", combo.strip().lower()):
        if name in _KEY_NAMES:
            keys.append(getattr(Key, _KEY_NAMES[name]))
        elif len(name) == 1:
            # By virtual key, so ctrl+s works whichever keyboard layout is active
            keys.append(KeyCode.from_vk(ord(name.upper())) if name.isascii() and name.isalnum() else KeyCode.from_char(name))
        else:
            return None
    return keys


def _corner_stop() -> None:
    import win32api
    if win32api.GetCursorPos() == (0, 0):
        raise RuntimeError("stopped: the mouse is in the top-left corner")


def press(combo: str) -> None:
    from pynput.keyboard import Controller
    _corner_stop()
    keys, kb = parse_keys(combo), Controller()
    for k in keys:
        kb.press(k)
    for k in reversed(keys):
        kb.release(k)
    time.sleep(0.05)


def _paste(text: str) -> None:
    """Put text in through the clipboard, then give the user's own copied text back."""
    import win32clipboard as cb
    import win32con

    def swap(new: str | None) -> str | None:
        for _ in range(10):
            try:
                cb.OpenClipboard()
                break
            except Exception:
                time.sleep(0.05)      # another program has it open
        else:
            raise RuntimeError("the clipboard is busy")
        try:
            old = cb.GetClipboardData(win32con.CF_UNICODETEXT) if cb.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT) else None
            if new is not None:
                cb.EmptyClipboard()
                cb.SetClipboardText(new, win32con.CF_UNICODETEXT)
            return old
        finally:
            cb.CloseClipboard()
    old = swap(text)
    press("ctrl+v")
    time.sleep(0.4)                  # the program reads the clipboard after the key press
    swap(old)


def type_text(text: str, hwnd: int) -> None:
    """Types any language; stops if another window takes the focus."""
    import win32gui
    from pynput.keyboard import Controller, Key
    kb = Controller()
    if not text.isascii():
        # Windows 11 apps garble Malayalam sent as key presses (seen in Notepad: every letter became the last one)
        for i, line in enumerate(text.replace("\r\n", "\n").split("\n")):
            _corner_stop()
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("another window came to the front, so I stopped typing")
            if i:
                kb.tap(Key.enter)
            if line:
                _paste(line)
        return
    for i, ch in enumerate(text.replace("\r\n", "\n")):
        if i % 20 == 0:
            _corner_stop()
            if win32gui.GetForegroundWindow() != hwnd:
                raise RuntimeError("another window came to the front, so I stopped typing")
        if ch in "\n\t":
            kb.tap(Key.enter if ch == "\n" else Key.tab)
        else:
            kb.type(ch)
        time.sleep(0.004)


def click_at(x: int, y: int, hwnd: int, kind: str = "click") -> None:
    import win32api
    import win32con
    import win32gui
    import win32process
    _corner_stop()
    on_top = win32gui.GetAncestor(win32gui.WindowFromPoint((x, y)), win32con.GA_ROOT)
    # Menus and drop-downs are windows of their own, in the same program
    if on_top != hwnd and win32process.GetWindowThreadProcessId(on_top)[1] != win32process.GetWindowThreadProcessId(hwnd)[1]:
        raise RuntimeError("something else is covering that spot")
    win32api.SetCursorPos((x, y))
    time.sleep(0.05)
    down, up = ((win32con.MOUSEEVENTF_RIGHTDOWN, win32con.MOUSEEVENTF_RIGHTUP) if kind == "right"
                else (win32con.MOUSEEVENTF_LEFTDOWN, win32con.MOUSEEVENTF_LEFTUP))
    for _ in range(2 if kind == "double" else 1):
        win32api.mouse_event(down, 0, 0)
        win32api.mouse_event(up, 0, 0)
        time.sleep(0.05)


def _dpi_aware() -> None:
    import ctypes
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except OSError:
        pass   # already set


def click_risk(exe: str, title: str, el: dict) -> str:
    """Why this click needs approval ('' if it doesn't)."""
    from core.approvals import RISKY_CLICK
    label = el["name"]
    if el["type"] in ("edit", "document", "tabitem", "combobox", "slider"):
        return ""
    if exe in _TERMINALS:
        return f"Click “{label or 'a control'}” in {title[:40]}"
    if not label:
        return f"Click an unnamed {el['type']} in {title[:40]}"
    if el["type"] in ("button", "splitbutton", "menuitem", "link") and (RISKY_CLICK.search(label) or _RISKY_LABEL.search(label)):
        return f"Click “{label[:60]}” in {title[:40]}"
    return ""


def type_risk(exe: str, title: str, el: dict | None, text: str) -> str:
    if el and el["password"]:
        return "Type into a password field"
    if exe in _TERMINALS or title.strip().lower() in _SHELL_TITLES or exe == "explorer.exe" and "\n" in text:
        return f"Type a command into {title[:40]}"
    if "\n" in text and exe in _MESSENGERS:
        return f"Type and send in {title[:40]}"
    if "\n" in text and exe in _BROWSERS:
        return f"Type and press Enter in {title[:40]}"
    return ""


def key_risk(exe: str, title: str, combo: str, el: dict | None) -> str:
    keys = set(re.split(r"\s*\+\s*", combo.lower()))
    if keys & {"win", "windows"} or keys & _RISKY_KEYS or keys >= {"alt", "f4"}:
        return f"Press {combo} in {title[:40]}"
    if keys & {"enter", "return", "space"}:
        if exe in _TERMINALS or title.strip().lower() in _SHELL_TITLES:
            return f"Press {combo} in {title[:40]}"
        if exe in _MESSENGERS or "ctrl" in keys:
            return f"Press {combo} in {title[:40]} (this may send something)"
        if exe in _BROWSERS and not re.search(r"address|search", (el or {}).get("name", ""), re.IGNORECASE):
            return f"Press {combo} on a web page (this may submit a form)"
        if el and el["type"] in ("button", "menuitem", "link", "splitbutton"):
            return click_risk(exe, title, el)
    return ""


class DesktopAgent:
    def __init__(self) -> None:
        self._hwnd = 0
        self._els: list[dict] = []
        self._looked_in = ""       # the request that last looked: input never goes to a window left from an earlier one
        self._lock = asyncio.Lock()

    # Everything below with a leading underscore runs on the UI thread
    def _find(self, query: str) -> int:
        import win32gui
        q = query.strip().lower()
        wins = [w for w in open_windows() if not off_limits(w[1], w[2])]
        if not q:
            return self._hwnd if self._hwnd and win32gui.IsWindow(self._hwnd) else (wins[0][0] if wins else 0)
        words = q.split()
        exact = [h for h, exe, t in wins if q in t.lower() or q == exe.removesuffix(".exe")]
        return (exact or [h for h, exe, t in wins if all(w in f"{t} {exe}".lower() for w in words)] or [0])[0]

    def _look(self, query: str = "") -> str:
        _dpi_aware()
        hwnd = self._find(query)
        if not hwnd:
            blocked = next((off_limits(e, t) for _, e, t in open_windows() if query and query.lower() in t.lower()), "")
            return (f"I can't use it: {blocked}." if blocked else f"No open window matches “{query}”. Open it first with <APP>open|name</APP>.") \
                + "\n" + self._list()
        if not bring_forward(hwnd):
            return f"Windows wouldn't let me bring “{title_of(hwnd)}” to the front. Ask the user to click on it."
        time.sleep(0.2)
        self._hwnd, self._els = hwnd, controls(hwnd)
        lines = [f"[{i}] {e['type']} {e['name'] or '(no name)'}" + (f" = “{e['value']}”" if e["value"] and e["value"] != e["name"] else "")
                 + (" (password)" if e["password"] else "") for i, e in enumerate(self._els, 1)]
        note = "" if len(lines) > 2 else ("\nThis program shows almost no controls to assistive tools; try keyboard shortcuts with "
                                          "keys|…, or tell the user it can't be operated this way.")
        return f"Window: {title_of(hwnd)}\nControls:\n" + "\n".join(lines) + note

    @staticmethod
    def _list() -> str:
        return "Open windows:\n" + "\n".join(f"- {t[:90]} ({e.removesuffix('.exe')})" for _, e, t in open_windows()
                                              if not off_limits(e, t))

    def _follow_dialog(self) -> None:
        """A click often opens a dialog of the same program: carry on in it."""
        import win32gui
        import win32process
        front = win32gui.GetForegroundWindow()
        if front and front != self._hwnd and title_of(front) and not off_limits(exe_of(front), title_of(front)):
            same = win32process.GetWindowThreadProcessId(front)[1] == win32process.GetWindowThreadProcessId(self._hwnd)[1]
            if same or not win32gui.IsWindow(self._hwnd):
                self._hwnd = front

    def _still(self, el: dict) -> dict | None:
        """The control may have moved since `look`: find it again now, never click a stale position."""
        for e in controls(self._hwnd):
            if (e["type"], e["name"], e["aid"]) == (el["type"], el["name"], el["aid"]) and \
                    abs(e["rect"][0] - el["rect"][0]) + abs(e["rect"][1] - el["rect"][1]) < 60:
                return e
        return None

    def _act(self, fn, *args) -> None:
        if not bring_forward(self._hwnd):
            raise RuntimeError("that window can't be brought to the front")
        fn(*args)
        time.sleep(0.7)
        self._follow_dialog()

    async def _allowed(self, why: str, detail: str) -> bool:
        if not why:
            return True
        from core.approvals import approvals
        return await approvals.request("DESKTOP", detail, why)

    async def handle_command(self, data: str) -> str:
        parts = (data or "windows").split("|", 2)
        action = parts[0].strip().lower()
        arg = parts[1].strip() if len(parts) > 1 else ""
        async with self._lock:
            try:
                if action in ("windows", "list"):
                    return await on_ui(self._list)
                if action in ("look", "focus", "see"):
                    self._looked_in = request_id.get()
                    return await on_ui(self._look, arg)
                if action == "wait":
                    await asyncio.sleep(min(float(arg or 2), 15))
                    return await on_ui(self._look, "")
                hwnd = await on_ui(self._find, "")
                if not hwnd or not self._hwnd or self._looked_in != request_id.get():
                    return "Error: call look|window name first, so the input goes to the right window."
                exe, title = await on_ui(exe_of, self._hwnd), await on_ui(title_of, self._hwnd)
                blocked = off_limits(exe, title)
                if blocked:
                    return f"I can't use it: {blocked}."
                if action == "read":
                    return await on_ui(window_text, self._hwnd) or "No readable text in this window."
                el = None
                if action in ("click", "double", "right", "type") and arg != "0":
                    if not arg.isdigit() or not 1 <= int(arg) <= len(self._els):
                        return f"There's no control [{arg}]. Call look to refresh the numbers."
                    el = self._els[int(arg) - 1]

                if action in ("click", "double", "right") and el:
                    if not await self._allowed(click_risk(exe, title, el), el["name"] or el["type"]):
                        return "The user declined that click. Do not retry it."
                    now = await on_ui(self._still, el)
                    if not now:
                        return "That control has moved or gone.\n" + await on_ui(self._look, "")
                    x, y = (now["rect"][0] + now["rect"][2]) // 2, (now["rect"][1] + now["rect"][3]) // 2
                    await on_ui(self._act, click_at, x, y, self._hwnd, action)
                    return f"Clicked “{el['name'] or el['type']}”.\n" + await on_ui(self._look, "")
                if action == "type" and len(parts) > 2:
                    text = parts[2]
                    target = el or await on_ui(focused)
                    if not await self._allowed(type_risk(exe, title, target, text), text):
                        return "The user declined typing that. Do not retry it."
                    if el:
                        now = await on_ui(self._still, el)
                        if not now:
                            return "That field has moved or gone.\n" + await on_ui(self._look, "")
                        r = now["rect"]
                        await on_ui(self._act, click_at, (r[0] + r[2]) // 2, (r[1] + r[3]) // 2, self._hwnd)
                    await on_ui(self._act, type_text, text, self._hwnd)
                    return "Typed it.\n" + await on_ui(self._look, "")
                if action in ("keys", "press", "key"):
                    if not parse_keys(arg):
                        return f"I don't know the key combination “{arg}”. Use for example ctrl+s, enter, alt+f, f5."
                    if not await self._allowed(key_risk(exe, title, arg, await on_ui(focused)), arg):
                        return "The user declined that key press. Do not retry it."
                    await on_ui(self._act, press, arg)
                    return f"Pressed {arg}.\n" + await on_ui(self._look, "")
                if action == "scroll":
                    def _scroll():
                        import win32api
                        import win32con
                        import win32gui
                        l, t, r, b = win32gui.GetWindowRect(self._hwnd)
                        win32api.SetCursorPos(((l + r) // 2, (t + b) // 2))
                        win32api.mouse_event(win32con.MOUSEEVENTF_WHEEL, 0, 0, 600 if arg.lower() == "up" else -600)
                    await on_ui(self._act, _scroll)
                    return await on_ui(self._look, "")
                return "DESKTOP actions: windows, look|window, click|n, double|n, right|n, type|n|text, keys|ctrl+s, scroll|down, read, wait|seconds."
            except Exception as e:
                logger.warning("desktop_agent_failed", action=action, error=str(e)[:200])
                return f"Error: {e}"


desktop_agent = DesktopAgent()
