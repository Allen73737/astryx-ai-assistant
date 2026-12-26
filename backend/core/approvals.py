"""Approvals — Astryx asks before doing anything risky.

Every tool call passes through `policy()`. Calls that run code, delete or overwrite, close apps, change
system settings, push to remote services or press "buy / send / submit" on a website pause until the
user approves — with the dialog in the app, or by saying/typing "yes" / "no". "Allow for this session"
skips the question for that tool until Astryx restarts.

This is what makes the agent safe to give real power: text the model reads (a web page, an email, a
document) can try to make it run something, but it can't click Approve.
"""

from __future__ import annotations

import asyncio
import os
import re
import uuid

import structlog

logger = structlog.get_logger(__name__)

TIMEOUT_S = 120
PHONE_TIMEOUT_S = 300
# "Allow for this session" would wave through code nobody has read
NEVER_REMEMBER = {"SKILL"}

YES_RE = re.compile(r"^\s*(yes|yeah|yep|yup|sure|ok(ay)?|approve[d]?|allow|go ahead|do it|confirm(ed)?|proceed|"
                    r"അതെ|ശരി|ചെയ്തോളൂ|ചെയ്യൂ)(?![\w\u0D00-\u0D7F])", re.IGNORECASE)   # \b fails after Malayalam vowel signs
NO_RE = re.compile(r"^\s*(no|nope|nah|deny|denied|don'?t|do not|stop|cancel|abort|reject|വേണ്ട|ഇല്ല)(?![\w\u0D00-\u0D7F])", re.IGNORECASE)

_SYSTEM_RISKY = {"lock", "close", "wifi", "bluetooth", "schedule", "shutdown", "restart", "sleep"}
_GIT_RISKY = {"push", "commit", "checkout", "clone", "reset", "pull"}
_DOCKER_RISKY = {"run", "stop", "rm", "rmi", "build"}
RISKY_CLICK = re.compile(r"\b(buy|pay|purchase|place (?:your )?order|checkout|check out|send|submit|delete|remove|"
                         r"confirm|transfer|post|publish|tweet|subscribe|unsubscribe|book now|reserve|sign up|"
                         r"log ?out|deactivate|cancel (?:my )?(?:order|subscription|account))\b", re.IGNORECASE)


def policy(tag: str, content: str) -> str | None:
    """A one-line description of why this call needs approval, or None if it can run straight away."""
    parts = [p.strip() for p in content.split("|")]
    action = parts[0].lower() if parts else ""
    if tag in ("CMD", "PYTHON", "SANDBOX"):
        return f"Run {'a shell command' if tag == 'CMD' else 'Python code' if tag == 'PYTHON' else 'code'} on your computer"
    if tag == "LEARN" and action in ("run", "replay", "do"):
        return f"Repeat the task you showed me: {parts[1] if len(parts) > 1 else ''}"
    if tag == "PHONE" and action == "file":
        return "Send a file to your phone through Telegram"
    if tag == "FILE":
        from core.undo import real_path
        path = real_path(parts[0]) if parts and parts[0] else ""
        if path and os.path.exists(path):
            return f"Overwrite the existing file {path}"
        return None
    if tag == "FILEMANAGE" and action in ("delete", "move", "unzip"):
        return f"{action.capitalize()} files"
    if tag == "APP" and action in ("close", "quit", "exit"):
        return "Close an application (unsaved work may prompt)"
    if tag == "TASKMGR" and action == "kill":
        return "Force-stop a running process"
    if tag == "SYSTEM" and action in _SYSTEM_RISKY:
        return f"Change a system setting ({action})"
    if tag == "GIT" and action in _GIT_RISKY:
        return f"git {action}"
    if tag == "DOCKER" and action in _DOCKER_RISKY:
        return f"docker {action}"
    if tag == "MCP" and action == "register":
        return "Register a new MCP server (runs a program on your computer)"
    if tag in ("SMS", "SELFDESTRUCT", "ROUTER", "BLUETOOTH"):
        return f"{tag.capitalize()} action"
    # DESKTOP and SKILL ask from inside core/desktop_agent.py and core/skill_forge.py, where the risk is known
    # HOME: locks/covers/alarms are checked by device type inside core/home_assistant.py
    return None


def detail_for(tag: str, content: str) -> str:
    """What the user reads before deciding."""
    if tag == "LEARN":
        from core.macros import macros
        name = macros.find((content.split("|") + [""])[1])
        return macros.show(name) if name else content
    return content


class Approvals:
    def __init__(self) -> None:
        self.pending: dict[str, dict] = {}
        self._futures: dict[str, asyncio.Future] = {}
        self.session_allowed: set[str] = set()

    async def request(self, tag: str, content: str, reason: str) -> bool:
        """Ask the user; resolves True (approved) or False (denied / timed out)."""
        if tag in self.session_allowed and tag not in NEVER_REMEMBER:
            return True
        from core.context import source
        from core.voice_id import voice_id
        from api.websockets import ws_manager
        from core.voice_engine import voice_engine
        rid = uuid.uuid4().hex[:8]
        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        item = {"id": rid, "tool": tag, "reason": reason, "detail": content[:12000],
                "can_remember": tag not in NEVER_REMEMBER}
        self.pending[rid], self._futures[rid] = item, fut
        logger.info("approval_requested", tool=tag, reason=reason)
        await ws_manager.broadcast_typed("approval_request", item)
        await ws_manager.broadcast_typed("routine_fired", {"title": "Astryx needs your approval", "body": reason})
        if voice_engine._in_conversation:
            how = "To agree, say: yes Astryx, go ahead and do it." if voice_id.enrolled else "Shall I go ahead?"
            asyncio.create_task(voice_engine.speak(f"I need your okay first: {reason}. {how}"))
        try:
            return await asyncio.wait_for(asyncio.shield(fut), timeout=PHONE_TIMEOUT_S if source.get() == "phone" else TIMEOUT_S)
        except asyncio.TimeoutError:
            return False
        finally:
            self.pending.pop(rid, None)
            self._futures.pop(rid, None)
            await ws_manager.broadcast_typed("approval_resolved", {"id": rid})

    def resolve(self, rid: str, approved: bool, remember: bool = False) -> bool:
        fut = self._futures.get(rid)
        if not fut or fut.done():
            return False
        if approved and remember and self.pending[rid]["tool"] not in NEVER_REMEMBER:
            self.session_allowed.add(self.pending[rid]["tool"])
        logger.info("approval_resolved", id=rid, approved=approved, remember=remember)
        fut.set_result(approved)
        return True

    def try_answer(self, message: str) -> bool:
        """A typed/spoken yes/no answers the oldest pending request. True if it was consumed."""
        if not self.pending:
            return False
        approved = bool(YES_RE.search(message))
        if not approved and not NO_RE.search(message):
            return False
        return self.resolve(next(iter(self.pending)), approved)


approvals = Approvals()
