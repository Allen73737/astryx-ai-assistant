"""Astryx Omega Backend — Full-Duplex FastAPI Command Center & Neural Core Server."""

from __future__ import annotations

import asyncio
import base64
import io
import json
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import structlog
from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from ai_engine import AIEngine, LLMService
from config import (
    FALLBACK_MODEL,
    FAST_MODEL,
    FULL_COMPUTER_ACCESS,
    GROQ_API_KEY,
    KNOWLEDGE_FOLDER,
    MODE_MODEL_CHAINS,
    PRIMARY_MODEL,
    VISION_MODEL,
    VOICE_PROFILES,
    WHISPER_CLOUD_MODEL,
    settings_manager,
)
from conversation_store import conversation_store
from memory_system import _extract_file_text, memory_manager
from security import security_manager
from sentinel import ProactiveSentinel
from tools import tool_registry
from voice_engine import VoiceEngine

structlog.configure(
    processors=[
        structlog.stdlib.add_log_level,
        structlog.dev.ConsoleRenderer(colors=True),
    ],
    logger_factory=structlog.PrintLoggerFactory(),
)
logger = structlog.get_logger(__name__)

active_websockets: list[WebSocket] = []
voice_engine = VoiceEngine()
ai_engine = AIEngine(voice_engine=voice_engine)


async def broadcast_ws(payload: dict[str, Any]) -> None:
    stale: list[WebSocket] = []
    for ws in list(active_websockets):
        try:
            await ws.send_json(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        if ws in active_websockets:
            active_websockets.remove(ws)


sentinel = ProactiveSentinel(broadcast_fn=broadcast_ws, voice_engine=voice_engine)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info(
        "astryx_omega_starting",
        tools=len(tool_registry.tools),
        memories=memory_manager.get_stats()["total_memories"],
        groq_enabled=bool(GROQ_API_KEY),
        primary_model=PRIMARY_MODEL,
    )
    sentinel.start()
    yield
    await sentinel.stop()
    voice_engine.stop()
    memory_manager.stop()
    logger.info("astryx_omega_stopped")


app = FastAPI(title="Astryx Omega AI Core", version="5.0.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Request Models ──
class ToolExecutionRequest(BaseModel):
    tool: str
    args: dict[str, Any] = {}

class TTSRequest(BaseModel):
    text: str
    language: str = "en"

class ConversationCreate(BaseModel):
    title: str = "New Directive"
    mode: str = "omega"

class ConversationUpdate(BaseModel):
    title: str | None = None
    pinned: bool | None = None
    mode: str | None = None

class MemoryCreate(BaseModel):
    text: str
    category: str = "fact"
    importance: int = 7
    pinned: bool = False
    tags: list[str] = []

class MemoryUpdate(BaseModel):
    content: str | None = None
    category: str | None = None
    importance: int | None = None
    pinned: bool | None = None
    tags: list[str] | None = None

class GraphRelationCreate(BaseModel):
    source: str
    relation: str
    target: str
    source_type: str = "entity"
    target_type: str = "entity"

class TaskCreate(BaseModel):
    title: str
    notes: str = ""
    priority: str = "medium"
    due_at: str = ""

class TaskUpdate(BaseModel):
    status: str

class ReminderCreate(BaseModel):
    message: str
    when: str
    repeat: str = "none"

class SettingsPatch(BaseModel):
    patch: dict[str, Any]

class ChatRESTRequest(BaseModel):
    text: str
    conv_id: str | None = None
    mode: str | None = None
    lang: str = "en"


# ═══════════════════════════════════════════════════════════════════════
#  CORE STATUS, SETTINGS, TOOLS & TELEMETRY
# ═══════════════════════════════════════════════════════════════════════

@app.get("/health")
async def health_check():
    providers = await LLMService.check_providers()
    mem_stats = memory_manager.get_stats()
    return {
        "status": "online",
        "assistant": "Astryx Omega",
        "version": "5.0.0",
        "full_computer_access": FULL_COMPUTER_ACCESS,
        "tools_count": len(tool_registry.tools),
        "providers": providers,
        "models": {
            "primary": PRIMARY_MODEL,
            "fast": FAST_MODEL,
            "fallback": FALLBACK_MODEL,
            "vision": VISION_MODEL,
            "whisper_cloud": WHISPER_CLOUD_MODEL,
        },
        "memory": mem_stats,
        "active_reminders": len(conversation_store.list_reminders(include_fired=False)),
        "open_tasks": len(conversation_store.list_tasks(status="open")),
        "settings": settings_manager.get_all(),
        # Backward-compat fields
        "local_only": settings_manager.get("local_only", False),
        "groq_cloud": "available" if providers["groq"]["available"] else "offline_or_local",
    }

@app.get("/settings")
async def get_settings():
    return {
        "settings": settings_manager.get_all(),
        "voice_profiles": VOICE_PROFILES,
        "modes": list(MODE_MODEL_CHAINS.keys()),
    }

@app.patch("/settings")
async def update_settings(req: SettingsPatch):
    updated = settings_manager.update(req.patch)
    await broadcast_ws({"type": "settings_updated", "payload": updated})
    return {"settings": updated}

@app.get("/telemetry")
async def get_telemetry():
    telem = sentinel.latest_telemetry or await asyncio.to_thread(tool_registry.get_telemetry_dict)
    return {"telemetry": telem, "alerts": list(sentinel.recent_alerts)}

@app.get("/processes")
async def get_processes(sort_by: str = "memory", limit: int = 20, q: str = ""):
    return {"processes": await asyncio.to_thread(tool_registry.get_processes_list, sort_by, limit, q)}

@app.post("/processes/{pid}/kill")
async def kill_pid(pid: int):
    return {"result": await asyncio.to_thread(tool_registry.kill_process, str(pid))}

@app.get("/windows")
async def get_windows():
    return {"windows": await asyncio.to_thread(tool_registry._enum_visible_windows)}

@app.get("/audit")
async def get_audit(limit: int = 60):
    return {"logs": security_manager.get_recent_logs(limit=limit)}

@app.delete("/audit")
async def clear_audit():
    security_manager.clear_logs()
    return {"status": "cleared"}

@app.get("/tools")
async def list_tools():
    return {"tools_count": len(tool_registry.tools), "tools": tool_registry.get_tool_schemas()}

@app.post("/tools/execute")
async def execute_tool_endpoint(req: ToolExecutionRequest):
    res = await asyncio.to_thread(tool_registry.execute_tool_rich, req.tool, req.args)
    return {"tool": req.tool, "result": res["text"], "duration_ms": res["duration_ms"], "status": res["status"]}

@app.post("/interrupt")
async def interrupt_all():
    ai_engine.interrupt()
    await broadcast_ws({"type": "stopped", "payload": "Interrupted by user."})
    await broadcast_ws({"type": "status", "payload": "idle"})
    return {"status": "interrupted"}

@app.post("/tts/test")
async def tts_test(req: TTSRequest):
    asyncio.create_task(voice_engine.speak_text(req.text, language=req.language))
    return {"status": "playing", "text": req.text}

@app.post("/tts/stop")
async def tts_stop():
    voice_engine.stop()
    await broadcast_ws({"type": "voice_state", "payload": {"speaking": False}})
    return {"status": "stopped"}

@app.post("/chat")
async def chat_rest(req: ChatRESTRequest):
    reply = await ai_engine.process_text_and_respond(req.text, req.lang, None, conv_id=req.conv_id, mode=req.mode)
    return {"reply": reply}


# ═══════════════════════════════════════════════════════════════════════
#  CONVERSATIONS
# ═══════════════════════════════════════════════════════════════════════

@app.get("/conversations")
async def list_conversations(search: str = "", limit: int = 50):
    return {"conversations": conversation_store.list_conversations(limit=limit, search=search or None)}

@app.post("/conversations")
async def create_conversation(req: ConversationCreate):
    return {"conversation": conversation_store.create_conversation(title=req.title, mode=req.mode)}

@app.get("/conversations/{conv_id}")
async def get_conversation(conv_id: str):
    conv = conversation_store.get_conversation(conv_id)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    msgs = conversation_store.get_messages(conv_id, limit=300)
    return {"conversation": conv, "messages": msgs}

@app.patch("/conversations/{conv_id}")
async def update_conversation(conv_id: str, req: ConversationUpdate):
    conv = conversation_store.update_conversation(conv_id, title=req.title, pinned=req.pinned, mode=req.mode)
    if not conv:
        raise HTTPException(404, "Conversation not found")
    return {"conversation": conv}

@app.delete("/conversations/{conv_id}")
async def delete_conversation(conv_id: str):
    ok = conversation_store.delete_conversation(conv_id)
    return {"deleted": ok}


# ═══════════════════════════════════════════════════════════════════════
#  SECOND BRAIN MEMORIES & KNOWLEDGE GRAPH
# ═══════════════════════════════════════════════════════════════════════

@app.get("/memories")
async def list_memories(category: str = "", query: str = "", pinned_only: bool = False, limit: int = 120):
    items = memory_manager.list_memories(
        category=category or None,
        pinned_only=pinned_only,
        query=query or None,
        limit=limit,
    )
    return {"memories": items, "stats": memory_manager.get_stats()}

@app.post("/memories")
async def create_memory(req: MemoryCreate):
    res = memory_manager.add_memory(req.text, category=req.category, importance=req.importance, pinned=req.pinned, source="user_ui", tags=req.tags)
    return res

@app.patch("/memories/{mem_id}")
async def update_memory(mem_id: str, req: MemoryUpdate):
    updated = memory_manager.update_memory(mem_id, content=req.content, category=req.category, importance=req.importance, pinned=req.pinned, tags=req.tags)
    if not updated:
        raise HTTPException(404, "Memory not found")
    return {"memory": updated}

@app.delete("/memories/{mem_id}")
async def delete_memory(mem_id: str):
    return {"deleted": memory_manager.delete_memory(mem_id)}

@app.get("/memories/export")
async def export_memories():
    return memory_manager.export_all()

@app.post("/kb/scan")
async def scan_knowledge_base():
    res = await asyncio.to_thread(memory_manager.index_folder, KNOWLEDGE_FOLDER)
    return res

@app.get("/graph")
async def get_graph(limit: int = 80):
    return memory_manager.get_graph_data(limit=limit)

@app.post("/graph/relation")
async def add_graph_relation(req: GraphRelationCreate):
    return memory_manager.add_relation(req.source, req.target, req.relation, source_type=req.source_type, target_type=req.target_type)

@app.delete("/graph/entity/{entity_id}")
async def delete_graph_entity(entity_id: str):
    return {"deleted": memory_manager.delete_entity(entity_id)}


# ═══════════════════════════════════════════════════════════════════════
#  TASKS, REMINDERS & FILE UPLOAD
# ═══════════════════════════════════════════════════════════════════════

@app.get("/tasks")
async def list_tasks(status: str = "all"):
    return {"tasks": conversation_store.list_tasks(status=None if status == "all" else status)}

@app.post("/tasks")
async def create_task(req: TaskCreate):
    return {"task": conversation_store.create_task(req.title, notes=req.notes, priority=req.priority, due_at=req.due_at)}

@app.patch("/tasks/{task_id}")
async def update_task(task_id: str, req: TaskUpdate):
    t = conversation_store.complete_task(task_id, done=(req.status == "done"))
    if not t:
        raise HTTPException(404, "Task not found")
    return {"task": t}

@app.delete("/tasks/{task_id}")
async def delete_task(task_id: str):
    return {"deleted": conversation_store.delete_task(task_id)}

@app.get("/reminders")
async def list_reminders(include_fired: bool = False):
    return {"reminders": conversation_store.list_reminders(include_fired=include_fired)}

@app.post("/reminders")
async def create_reminder(req: ReminderCreate):
    from tools import _parse_trigger_time
    trig = _parse_trigger_time(req.when)
    return {"reminder": conversation_store.create_reminder(req.message, trig, repeat=req.repeat)}

@app.delete("/reminders/{rem_id}")
async def delete_reminder(rem_id: str):
    return {"deleted": conversation_store.delete_reminder(rem_id)}

@app.post("/upload")
async def upload_file(file: UploadFile = File(...), index_to_memory: bool = Form(False)):
    raw = await file.read()
    name = file.filename or "attachment"
    ext = Path(name).suffix.lower()
    if ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif"):
        try:
            from PIL import Image
            with Image.open(io.BytesIO(raw)) as img:
                rgb = img.convert("RGB")
                rgb.thumbnail((1280, 1280))
                buf = io.BytesIO()
                rgb.save(buf, format="JPEG", quality=82, optimize=True)
                data_url = "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception:
            mime = f"image/{ext.lstrip('.').replace('jpg', 'jpeg')}"
            data_url = f"data:{mime};base64," + base64.b64encode(raw).decode("ascii")
        return {"name": name, "kind": "image", "size": len(raw), "data_url": data_url}

    # Document / code / text extraction
    with tempfile.NamedTemporaryFile(suffix=ext, delete=False) as tf:
        tf.write(raw)
        tmp_path = Path(tf.name)
    try:
        text = await asyncio.to_thread(_extract_file_text, tmp_path)
        indexed_chunks = 0
        if index_to_memory and text.strip():
            dest = KNOWLEDGE_FOLDER / name
            dest.write_bytes(raw)
            indexed_chunks = await asyncio.to_thread(memory_manager.index_file, dest)
        return {
            "name": name,
            "kind": "document",
            "size": len(raw),
            "content_text": text[:12000],
            "indexed_chunks": indexed_chunks,
        }
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except Exception:
            pass


# ═══════════════════════════════════════════════════════════════════════
#  FULL-DUPLEX WEBSOCKET
# ═══════════════════════════════════════════════════════════════════════

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    active_websockets.append(websocket)
    logger.info("ws_connected", clients=len(active_websockets))

    try:
        await websocket.send_json({
            "type": "system_ready",
            "payload": {
                "message": "Astryx Omega Mark V Online",
                "tools_count": len(tool_registry.tools),
                "memory_stats": memory_manager.get_stats(),
                "settings": settings_manager.get_all(),
                "primary_model": PRIMARY_MODEL,
            },
        })
        if sentinel.latest_telemetry:
            await websocket.send_json({"type": "telemetry", "payload": sentinel.latest_telemetry})

        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
                mtype = msg.get("type")
                payload = msg.get("payload")

                if mtype == "ping":
                    await websocket.send_json({"type": "pong"})

                elif mtype == "interrupt":
                    ai_engine.interrupt()
                    await websocket.send_json({"type": "stopped", "payload": "Stopped."})
                    await websocket.send_json({"type": "status", "payload": "idle"})

                elif mtype == "stop_tts":
                    voice_engine.stop()
                    await websocket.send_json({"type": "voice_state", "payload": {"speaking": False}})

                elif mtype == "set_mode":
                    mode = str(payload or "omega").lower()
                    if mode in MODE_MODEL_CHAINS:
                        updated = settings_manager.update({"mode": mode})
                        await broadcast_ws({"type": "settings_updated", "payload": updated})

                elif mtype == "audio_chunk":
                    if isinstance(payload, dict):
                        audio_b64 = payload.get("audio", "")
                        conv_id = payload.get("conv_id")
                        mode = payload.get("mode")
                    else:
                        audio_b64 = str(payload or "")
                        conv_id = None
                        mode = None
                    if audio_b64:
                        asyncio.create_task(ai_engine.handle_audio_chunk(audio_b64, websocket, conv_id=conv_id, mode=mode))

                elif mtype == "chat":
                    if isinstance(payload, str):
                        text, lang, conv_id, mode, atts = payload, "en", None, None, None
                    else:
                        p = payload or {}
                        text = p.get("text", "")
                        lang = p.get("lang", "en")
                        conv_id = p.get("conv_id")
                        mode = p.get("mode")
                        atts = p.get("attachments") or []
                    if text and text.strip():
                        asyncio.create_task(
                            ai_engine.process_text_and_respond(
                                text, lang, websocket, conv_id=conv_id, mode=mode, attachments=atts
                            )
                        )

                elif mtype == "execute_tool":
                    p = payload or {}
                    tname = p.get("tool", "")
                    targs = p.get("args", {})
                    if tname:
                        res = await asyncio.to_thread(tool_registry.execute_tool_rich, tname, targs)
                        await websocket.send_json({"type": "tool_result", "payload": {"tool": tname, "result": res["text"], "duration_ms": res["duration_ms"], "status": res["status"]}})
            except Exception as e:
                logger.error("ws_message_error", error=str(e))
                await websocket.send_json({"type": "error", "payload": str(e)})

    except WebSocketDisconnect:
        if websocket in active_websockets:
            active_websockets.remove(websocket)
        logger.info("ws_disconnected", remaining=len(active_websockets))


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8002, log_level="info")
