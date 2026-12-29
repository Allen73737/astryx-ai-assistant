"""Screen-aware help — Astryx looks at what you're working on and helps with it.

Triggers: Ctrl+Alt+S, or saying "look at my screen" / "what's this error" / "help me with this".
The Electron main process takes the screenshot with Astryx hidden (so it sees your work, not
itself); the vision model describes it and answers; the description stays in context for a few
minutes so follow-up questions ("how do I fix that?") know what was on screen.
"""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import structlog

from core.owner import owner

logger = structlog.get_logger(__name__)

CONTEXT_TTL_S = 600

TRIGGER_RE = re.compile(
    r"\b(look at|see|check|read|scan|analy[sz]e|what'?s on|whats on) (my|the|this) (screen|display|monitor|window)\b|"
    r"\bwhat am i looking at\b|\bwhat'?s (this|that) (error|message|popup|warning)\b|"
    r"\bhelp me with (this|what i'?m (doing|working on)|this screen)\b|\bon my screen\b", re.I)


class ScreenAssist:
    def __init__(self) -> None:
        self._context: tuple[float, str] | None = None
        self._last_path: str = ""

    def is_request(self, message: str) -> bool:
        return bool(TRIGGER_RE.search(message or ""))

    def context_block(self) -> str:
        if not self._context or time.monotonic() - self._context[0] > CONTEXT_TTL_S:
            return ""
        return ("\n\nSCREEN CONTEXT — a few minutes ago you looked at the user's screen. It showed:\n"
                + self._context[1] + "\nUse this for follow-up questions about 'this', 'that error', etc.")

    async def analyze(self, path: str, question: str = "") -> str:
        """Returns the spoken-style reply; keeps a detailed description for follow-ups."""
        from core.local_llm_client import lm_client
        ask = question.strip() or "What am I working on, and what would help me most right now?"
        prompt = (
            "You are ASTRYX, the user's personal assistant, looking at a screenshot of their screen.\n"
            "Write two sections exactly:\n"
            "DESCRIPTION: what app/site is open and what the user is doing; transcribe any error messages, "
            "code, dialog text or key numbers exactly (this is kept as context, be thorough but under 200 words).\n"
            f"REPLY: answer the user's request — \"{ask}\" — like a sharp assistant talking: concrete, "
            "2-5 sentences; if there is an error, say what it means and the fix. Address them as " + owner.call + "."
        )
        raw = await lm_client.analyze_image(path, prompt, max_tokens=1500)
        raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.S).strip()
        if raw.startswith("Error"):
            logger.warning("screen_analyze_failed", result=raw[:120])
            return f"I couldn't get a clear look at your screen just now, {owner.call} — the vision model didn't respond."
        m = re.search(r"DESCRIPTION:\s*(.*?)\s*REPLY:\s*(.*)", raw, re.S | re.I)
        description, reply = (m.group(1).strip(), m.group(2).strip()) if m else (raw, raw)
        self._context = (time.monotonic(), description)
        return reply

    async def handle(self, path: str, question: str = "") -> None:
        """Analyze a captured screenshot, show + speak the answer, and keep listening for follow-ups."""
        from api.websockets import ws_manager
        from core.voice_engine import voice_engine
        if not path or not os.path.exists(path):
            await ws_manager.broadcast_typed("chat_response", {
                "id": f"screen-{time.time()}", "content": f"Screen capture failed, {owner.call}.", "model": "screen-assist",
                "done": True})
            return
        # Keep only the latest capture on disk
        if self._last_path and self._last_path != path:
            Path(self._last_path).unlink(missing_ok=True)
        self._last_path = path

        await ws_manager.broadcast_typed("status", {"orb_state": "processing"})
        reply = await self.analyze(path, question)
        await ws_manager.broadcast_typed("chat_response", {
            "id": f"screen-{time.time()}", "content": "🖥️ " + reply, "model": "screen-assist", "done": True})
        try:
            from core.orchestrator import orchestrator
            orchestrator._remember(question or "[looked at my screen]", reply)
        except Exception:
            pass
        if not voice_engine._in_conversation:
            await voice_engine._activate(silent=True)   # follow-ups can be spoken straight away
        await voice_engine.speak(reply)


screen_assist = ScreenAssist()
