"""Self-check — did the action really work?

After a tool reports success, `check()` looks at the computer itself: is the file there with that text, did the
window appear, is the reminder in the list. The finding goes back to the model with the result, so a failure
leads to another attempt instead of a cheerful "done". Uses no AI requests.

`false_claim()` catches the other failure: a reply that says something was done when no tool ran.
"""

from __future__ import annotations

import asyncio
import os
import re

import structlog

logger = structlog.get_logger(__name__)

_FAILED = re.compile(r"^\W*(?:error\b|failed\b|invalid\b|unknown (?:\w+ )?action|system control failed|couldn'?t|could not|"
                     r"(?:source|file|file or folder|zip file|source path) not found|no (?:routine|trigger) matching|"
                     r"[\w-]+ error:|i couldn'?t)", re.IGNORECASE)
_ADD = {"ROUTINE": ("add", "create", "remind", "schedule", "delete", "remove", "cancel"),
        "TRIGGER": ("add", "create", "delete", "remove"),
        "TODO": ("add", "delete"), "NOTES": ("save", "add", "delete"), "CALENDAR": ("add", "delete"),
        "FINANCE": ("add_expense",), "HEALTH": ("log_workout", "log_water", "log_medication")}

_CLAIM_EN = re.compile(r"\b(?:i(?:'ve| have| just)?|it'?s|that'?s|has been|have been|is now|are now|all)\s+(?:now |already |successfully |just |been )*"
                       r"(?:opened|closed|set|added|sent|created|deleted|removed|scheduled|saved|moved|copied|renamed|booked|"
                       r"cancell?ed|turned (?:on|off)|muted|installed|downloaded|written|updated|started|done|undone|open|on it)\b|"
                       r"^\W*(?:done|opened|added|saved|deleted|reminder set)\b|\b(?:reminder|alarm|event|task|note) (?:is )?(?:set|added|saved|created)\b",
                       re.IGNORECASE)
_CLAIM_ML = re.compile(r"(?:ചെയ്തു|ചേർത്തു|തുറന്നു|അടച്ചു|അയച്ചു|വെച്ചു|വച്ചു|മാറ്റി|സേവ് ആയി|നീക്കി|ഇട്ടു|ചെയ്തിട്ടുണ്ട്|തുറന്നിട്ടുണ്ട്|വെച്ചിട്ടുണ്ട്)")


def looks_failed(result: str) -> bool:
    return bool(_FAILED.match(result or ""))


def false_claim(reply: str) -> bool:
    """The reply says an action happened. (Only asked when no tool ran for a request to do something.)"""
    text = re.sub(r"```.*?```", "", reply, flags=re.DOTALL).strip()
    if not text or text.endswith("?"):
        return False
    return bool(_CLAIM_EN.search(text) or _CLAIM_ML.search(text))


def _windows() -> dict[int, str]:
    import win32gui
    found: dict[int, str] = {}

    def cb(hwnd, _):
        if win32gui.IsWindowVisible(hwnd) and win32gui.GetWindowText(hwnd).strip():
            found[hwnd] = win32gui.GetWindowText(hwnd).lower()
        return True
    win32gui.EnumWindows(cb, None)
    return found


async def before(tag: str, content: str) -> dict | None:
    """What the check needs to compare against."""
    if tag == "APP" and content.split("|")[0].strip().lower() in ("open", "launch", "close", "quit", "exit"):
        return {"windows": await asyncio.to_thread(_windows)}
    return None


async def _app(content: str, was: dict[int, str]) -> tuple[bool | None, str]:
    action, _, name = content.partition("|")
    action, name = action.strip().lower(), name.strip().lower()
    words = [w for w in re.findall(r"\w+", name) if len(w) > 2]
    matches = lambda title: any(w in title for w in words)   # noqa: E731
    if action in ("open", "launch"):
        for _ in range(12):
            now = await asyncio.to_thread(_windows)
            if any(h not in was for h in now) or any(matches(t) for t in now.values()):
                return True, f"a window for {name} is open"
            await asyncio.sleep(0.5)
        return None, f"no window for {name} has appeared after 6 seconds; it may still be loading"
    targets = [h for h, t in was.items() if matches(t)]
    for _ in range(8):
        now = await asyncio.to_thread(_windows)
        if not any(h in now for h in targets):
            return (True, f"{name} has closed") if targets else (None, "")
        await asyncio.sleep(0.5)
    return False, f"{name} is still open; it may be asking to save work"


def _files(tag: str, content: str) -> tuple[bool | None, str]:
    from core.undo import real_path
    parts = [p.strip() for p in content.split("|")]
    if tag == "FILE":
        path, _, text = content.partition("|")
        path = real_path(path)
        try:
            with open(path, encoding="utf-8") as f:
                same = f.read().strip() == text.replace("\r\n", "\n").strip()
        except (OSError, UnicodeDecodeError):
            return False, f"{path} can't be read back"
        return (True, f"{path} exists with that content") if same else (False, f"{path} does not contain the text given")
    action = parts[0].lower()
    src = real_path(parts[1]) if len(parts) > 1 else ""
    dst = real_path(parts[2]) if len(parts) > 2 else ""
    if action == "delete":
        return (not os.path.exists(src), f"{src} {'still exists' if os.path.exists(src) else 'is gone'}")
    if action in ("copy", "move", "zip", "unzip") and dst:
        if not os.path.exists(dst):
            return False, f"{dst} does not exist"
        if action == "move" and os.path.exists(src) and src != dst:
            return False, f"{src} is still there"
        return True, f"{dst} exists"
    return None, ""


async def check(tag: str, content: str, state: dict | None, changed: bool) -> tuple[bool | None, str]:
    """(True confirmed / False failed / None can't tell, what was found). `changed`: the undo journal saw a difference."""
    try:
        action = content.split("|")[0].strip().lower()
        if tag == "APP" and state:
            return await _app(content, state["windows"])
        if tag in ("FILE", "FILEMANAGE"):
            return await asyncio.to_thread(_files, tag, content)
        if action in _ADD.get(tag, ()):
            return (True, "the change is saved") if changed else (False, "nothing was changed in the saved data")
    except Exception as e:
        logger.warning("verify_failed", tool=tag, error=str(e)[:150])
    return None, ""
