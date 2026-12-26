"""App launcher — opens (and closes) any installed software by name.

Indexes everything in the Start menu (Win32 and Microsoft Store apps, via Get-StartApps) plus
desktop shortcuts, then fuzzy-matches what the user said: "open vs code", "launch spotify and discord",
"start photoshop". Windows tools, Settings pages and common folders are built in; when no app matches,
well-known websites ("open youtube") open in the browser instead.

  <APP>open|name[, name…]</APP>   <APP>close|name</APP>   <APP>list|filter</APP>   <APP>find|name</APP>

Closing asks the app to close normally (no force-kill), so it can prompt to save unsaved work.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import os
import re
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

REFRESH_S = 900
CONFIDENT = 0.85


@dataclass
class App:
    name: str
    target: str          # AppUserModelID, .lnk path, executable, URI or folder
    kind: str            # "start" | "shortcut" | "builtin"


# Spoken names → the Start-menu name they mean
ALIASES = {
    "vs code": "visual studio code", "vscode": "visual studio code", "code": "visual studio code",
    "ppt": "powerpoint", "power point": "powerpoint", "ms word": "word", "microsoft word": "word",
    "ms excel": "excel", "microsoft excel": "excel", "chrome": "google chrome", "edge": "microsoft edge",
    "teams": "microsoft teams", "store": "microsoft store", "photos": "photos", "files": "file explorer",
    "explorer": "file explorer", "my computer": "file explorer", "this pc": "file explorer",
    "calc": "calculator", "cmd": "command prompt", "terminal": "windows terminal", "obs": "obs studio",
    "ps": "adobe photoshop", "photoshop": "adobe photoshop", "premiere": "adobe premiere pro",
    "illustrator": "adobe illustrator", "acrobat": "adobe acrobat", "android studio": "android studio",
    "pycharm": "pycharm", "intellij": "intellij idea", "vlc": "vlc media player", "whatsapp desktop": "whatsapp",
}

_SYS = os.environ.get("SystemRoot", r"C:\Windows")
_HOME = Path.home()
BUILTINS = [
    App("File Explorer", "explorer.exe", "builtin"), App("Task Manager", "taskmgr.exe", "builtin"),
    App("Control Panel", "control.exe", "builtin"), App("Command Prompt", "cmd.exe", "builtin"),
    App("PowerShell", "powershell.exe", "builtin"), App("Windows Terminal", "wt.exe", "builtin"),
    App("Calculator", "calc.exe", "builtin"), App("Notepad", "notepad.exe", "builtin"),
    App("Paint", "mspaint.exe", "builtin"), App("Snipping Tool", "ms-screenclip:", "builtin"),
    App("Camera", "microsoft.windows.camera:", "builtin"), App("Registry Editor", "regedit.exe", "builtin"),
    App("Device Manager", "devmgmt.msc", "builtin"), App("Disk Management", "diskmgmt.msc", "builtin"),
    App("Settings", "ms-settings:", "builtin"), App("Bluetooth settings", "ms-settings:bluetooth", "builtin"),
    App("Wi-Fi settings", "ms-settings:network-wifi", "builtin"), App("Display settings", "ms-settings:display", "builtin"),
    App("Sound settings", "ms-settings:sound", "builtin"), App("Windows Update", "ms-settings:windowsupdate", "builtin"),
    App("Apps settings", "ms-settings:appsfeatures", "builtin"), App("Battery settings", "ms-settings:batterysaver", "builtin"),
    App("Storage settings", "ms-settings:storagesense", "builtin"), App("Privacy settings", "ms-settings:privacy", "builtin"),
    App("Downloads", str(_HOME / "Downloads"), "builtin"), App("Documents", str(_HOME / "Documents"), "builtin"),
    App("Desktop", str(_HOME / "Desktop"), "builtin"), App("Pictures", str(_HOME / "Pictures"), "builtin"),
    App("Music", str(_HOME / "Music"), "builtin"), App("Videos", str(_HOME / "Videos"), "builtin"),
]
_SKIP = re.compile(r"uninstall|readme|read me|release notes|documentation|help|website|license|manual|"
                   r"what's new|support|feedback hub|on the web", re.IGNORECASE)


def _norm(s: str) -> str:
    s = re.sub(r"\(.*?\)|\b(x64|x86|64-bit|32-bit)\b", "", s.lower())
    return re.sub(r"[^a-z0-9+#.\s-]", " ", s).replace("-", " ").strip()


def _score(query: str, name: str) -> float:
    q, n = _norm(query), _norm(name)
    if not q or not n:
        return 0.0
    if q == n:
        return 1.0
    qt, nt = q.split(), n.split()
    if n.startswith(q + " ") or n.endswith(" " + q):
        return 0.93 - 0.01 * (len(nt) - len(qt))          # "word" → "word 2016"; shorter names win
    if all(t in nt for t in qt):
        return 0.88 - 0.01 * (len(nt) - len(qt))
    # "microsoft word" → "word": every name token in the query
    if all(t in qt for t in nt) and len(nt) >= 1 and len(n) >= 4:
        return 0.86
    return difflib.SequenceMatcher(None, q, n).ratio() * 0.9


class AppLauncher:
    def __init__(self) -> None:
        self.apps: list[App] = []
        self._indexed_at = 0.0
        self._lock = asyncio.Lock()

    # ─── Index ────────────────────────────────────────────────
    async def _ensure_index(self) -> None:
        if self.apps and time.time() - self._indexed_at < REFRESH_S:
            return
        async with self._lock:
            if self.apps and time.time() - self._indexed_at < REFRESH_S:
                return
            self.apps = await asyncio.to_thread(self._build_index)
            self._indexed_at = time.time()
            logger.info("app_index_built", apps=len(self.apps))

    def _build_index(self) -> list[App]:
        apps: dict[str, App] = {}
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
                capture_output=True, text=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            rows = json.loads(out.stdout or "[]")
            for r in rows if isinstance(rows, list) else [rows]:
                name, appid = (r.get("Name") or "").strip(), (r.get("AppID") or "").strip()
                if name and appid and not _SKIP.search(name):
                    apps.setdefault(name.lower(), App(name, appid, "start"))
        except Exception as e:
            logger.warning("start_apps_index_failed", error=str(e)[:160])

        desktops = [_HOME / "Desktop", _HOME / "OneDrive" / "Desktop", Path(os.environ.get("PUBLIC", r"C:\Users\Public")) / "Desktop"]
        for d in desktops:
            if d.is_dir():
                for f in list(d.glob("*.lnk")) + list(d.glob("*.url")):
                    if not _SKIP.search(f.stem):
                        apps.setdefault(f.stem.lower(), App(f.stem, str(f), "shortcut"))
        for b in BUILTINS:
            apps.setdefault(b.name.lower(), b)
        return list(apps.values())

    async def find(self, query: str) -> tuple[App | None, float]:
        await self._ensure_index()
        q = _norm(query)
        q = ALIASES.get(q, q)
        best, best_score = None, 0.0
        for app in self.apps:
            s = _score(q, app.name)
            if s > best_score:
                best, best_score = app, s
        return best, best_score

    # ─── Actions ──────────────────────────────────────────────
    @staticmethod
    def _launch(app: App) -> None:
        t = app.target
        if app.kind == "start" and not os.path.isabs(t):
            # Store apps and Start entries launch through the shell by their AppUserModelID
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{t}"])
        elif t.endswith(".exe") and not os.path.isabs(t):
            subprocess.Popen(["cmd", "/c", "start", "", t], creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            os.startfile(t)   # shortcuts, URIs (ms-settings:), folders, full paths

    async def open(self, query: str) -> tuple[str, bool]:
        """(message, opened). Falls back to a known website when no installed app matches."""
        from core.browser_bridge import site_url
        app, score = await self.find(query)
        if app and score >= CONFIDENT:
            try:
                await asyncio.to_thread(self._launch, app)
                logger.info("app_opened", query=query, app=app.name, score=round(score, 2))
                return app.name, True
            except Exception as e:
                return f"couldn't start {app.name} ({e})", False
        url = site_url(query)
        if url:
            import webbrowser
            webbrowser.open(url)
            return f"{query.strip().title()} (in the browser)", True
        if app and score >= 0.6:
            return f"no exact match for “{query}” — closest is {app.name}", False
        return f"nothing called “{query}” is installed", False

    async def close(self, query: str) -> str:
        app, score = await self.find(query)
        if not app or score < CONFIDENT:
            return f"I couldn't find an open app matching “{query}”."
        exe = await asyncio.to_thread(self._exe_for, app)
        if not exe:
            return f"I can't tell which process belongs to {app.name}."
        # No /F: the app gets a normal close request and can ask to save unsaved work
        proc = await asyncio.create_subprocess_exec("taskkill", "/IM", exe, "/T",
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
        _, err = await proc.communicate()
        return f"Asked {app.name} to close." if proc.returncode == 0 else \
            f"{app.name} doesn't seem to be running." if b"not found" in err else f"Couldn't close {app.name}."

    @staticmethod
    def _exe_for(app: App) -> str:
        t = app.target
        if t.lower().endswith(".exe"):
            return os.path.basename(t)
        if t.lower().endswith(".lnk"):
            try:
                import win32com.client
                return os.path.basename(win32com.client.Dispatch("WScript.Shell").CreateShortCut(t).TargetPath)
            except Exception:
                return ""
        # Store apps: match a running process by name ("Spotify" → Spotify.exe)
        import psutil
        want = _norm(app.name).replace(" ", "")
        for p in psutil.process_iter(["name"]):
            n = (p.info["name"] or "").lower()
            if n.endswith(".exe") and n[:-4].replace(" ", "") in (want, want.split()[0] if want else ""):
                return p.info["name"]
        return ""

    async def open_many(self, text: str) -> str:
        names = [n for n in re.split(r",|\band\b|&", text) if n.strip()]
        opened, failed = [], []
        for n in names:
            msg, ok = await self.open(n)
            (opened if ok else failed).append(msg)
        parts = []
        if opened:
            parts.append("Opening " + ", ".join(opened) + ".")
        if failed:
            parts.append("Couldn't open: " + "; ".join(failed) + ".")
        return " ".join(parts)

    async def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "list").split("|")]
        action = parts[0].lower()
        arg = "|".join(parts[1:]).strip()
        if action in ("open", "launch", "start", "run") and arg:
            return await self.open_many(arg)
        if action in ("close", "quit", "exit") and arg:
            return await self.close(arg)
        if action == "find" and arg:
            app, score = await self.find(arg)
            return f"Best match for “{arg}”: {app.name} ({score:.0%})" if app else "No match."
        await self._ensure_index()
        names = sorted(a.name for a in self.apps if not arg or arg.lower() in a.name.lower())
        return f"{len(names)} apps" + (f" matching “{arg}”" if arg else "") + ": " + ", ".join(names[:120])


app_launcher = AppLauncher()

# "open spotify", "launch vs code and discord", "close notepad" — direct commands with no other words
COMMAND_RE = re.compile(
    r"^\s*(?:hey\s+)?(?:astryx[,\s]+)?(?:please\s+|can you\s+|could you\s+)?"
    r"(open|launch|start|run|fire up|close|quit|exit)\s+(?:up\s+)?(?:the\s+|my\s+)?(.+?)"
    r"(?:\s+(?:app|application|for me|please|now))*\s*[.!?]*\s*$", re.IGNORECASE)


async def try_fast_command(message: str) -> str | None:
    """Handles a bare open/close command instantly when every named target is confidently known."""
    m = COMMAND_RE.match(message)
    if not m or re.search(r"\bprotocol\b|\bmode\b|\btimer\b|\bsearch\b|\bfind\b|\bpresentation on\b", message, re.IGNORECASE):
        return None
    verb, rest = m.group(1).lower(), m.group(2)
    names = [n.strip() for n in re.split(r",|\band\b|&", rest) if n.strip()]
    if not names or len(names) > 4:
        return None
    from core.browser_bridge import site_url
    for n in names:
        app, score = await app_launcher.find(n)
        if not (app and score >= CONFIDENT) and not (verb not in ("close", "quit", "exit") and site_url(n)):
            return None   # something we're unsure about: let the model handle it
    if verb in ("close", "quit", "exit"):
        return " ".join([await app_launcher.close(n) for n in names])
    return await app_launcher.open_many(rest)
