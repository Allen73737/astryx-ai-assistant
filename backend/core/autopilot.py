"""Autopilot panel — one place in the app for AI providers, phone, triggers, undo, taught tasks, skills and voice ID.

Messages "autopilot_<action>" arrive here (from this computer only, checked in main.py); each returns a short note
for the user, and the panel then reloads everything.
"""

from __future__ import annotations

import asyncio


async def snapshot(note: str = "") -> dict:
    from core.macros import macros
    from core.phone_link import phone_link
    from core.providers import providers
    from core.skill_forge import skill_forge
    from core.triggers import triggers
    from core.undo import undo
    from core.voice_id import voice_id
    return {"note": note, "providers": await asyncio.to_thread(providers.listing), "phone": phone_link.status(),
            "triggers": triggers.listing(), "undo": undo.listing()[:15], "macros": macros.listing(),
            "recording": macros.recording, "skills": await asyncio.to_thread(skill_forge.listing), "voice_id": voice_id.status()}


async def handle(action: str, p: dict) -> str:
    from core.macros import macros
    from core.phone_link import phone_link
    from core.providers import providers
    from core.skill_forge import skill_forge
    from core.triggers import triggers
    from core.undo import undo
    from core.voice_engine import voice_engine
    from core.voice_id import voice_id
    from api.websockets import ws_manager

    text = lambda k: str(p.get(k, "")).strip()   # noqa: E731
    if action == "provider_connect":
        return await providers.connect(text("name"), text("key"), text("url"), text("model"))
    if action == "provider_disconnect":
        return await asyncio.to_thread(providers.disconnect, text("name"))
    if action == "phone_connect":
        return await phone_link.connect(text("token"))
    if action == "phone_code":
        phone_link.new_code()
        return ""
    if action == "phone_disconnect":
        return await phone_link.disconnect()
    if action == "trigger_add":
        return triggers.add(text("event"), [str(a) for a in p.get("args") or []], text("prompt"))
    if action == "trigger_toggle":
        return triggers.set_enabled(text("id"), bool(p.get("enabled")))
    if action == "trigger_delete":
        return triggers.delete(text("id"))
    if action == "undo":
        return await undo.handle_command(text("id") or "last")
    if action == "macro_start":
        return await macros.start(text("name"))
    if action == "macro_stop":
        return await macros.stop()
    if action == "macro_run":
        from core.tool_registry import tool_registry      # asks for approval, and is logged, like any tool call
        out = await tool_registry._run_one("LEARN", f"run|{text('name').replace('|', ' ')}")
        return out.strip().strip("[]").split(": ", 1)[-1]
    if action == "macro_delete":
        return await macros.handle_command(f"delete|{text('name')}")
    if action == "skill_delete":
        return skill_forge.delete(text("name"))
    if action == "voice_start":
        note = await voice_id.begin()
        if voice_id.enrolling:
            voice_engine._in_conversation = True      # the microphone then sends whole sentences
            await ws_manager.broadcast_typed("conversation_started", {})
        await ws_manager.broadcast_typed("voice_id_status", voice_id.status(note))
        return note
    if action == "voice_cancel":
        voice_id.enrolling = False
        voice_engine._in_conversation = False
        await ws_manager.broadcast_typed("conversation_ended", {})
        await ws_manager.broadcast_typed("voice_id_status", voice_id.status())
        return "Cancelled."
    if action == "voice_forget":
        return voice_id.forget()
    return ""
