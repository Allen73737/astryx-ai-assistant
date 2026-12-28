"""Astryx Omega AI Engine — Hyper-Memory ReAct Core, Vision, Multi-Agent Swarm & Hybrid STT.

Key breakthroughs:
  - Total Anti-Forgetting: every turn auto-injects pinned core memories, hybrid RRF recall,
    Knowledge Graph relations, open tasks/reminders, rolling summary, recent chat window,
    and cross-session past-chat hits.
  - Background Auto-Consolidation: automatically extracts durable facts & graph triples
    after every exchange so Astryx learns permanently without being asked.
  - Automatic Rolling Compaction: summarizes older turns so 500+ message threads stay sharp.
  - Parallel Async Tool Calls + Vision Injection + Self-Healing Multi-Model Failover.
  - Multi-Agent Swarm Mode: Planner -> Parallel Specialists (with live web tools) -> Synthesizer.
  - Groq Whisper Large v3 Turbo STT with lazy local faster-whisper offline fallback.
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import platform
import re
import tempfile
import time
from datetime import datetime
from typing import Any, Callable, Awaitable

import aiohttp
import structlog

from config import (
    FALLBACK_MODEL,
    FAST_MODEL,
    GROQ_API_KEY,
    GROQ_AUDIO_URL,
    GROQ_URL,
    LM_STUDIO_MODELS_URL,
    LM_STUDIO_URL,
    MODE_MODEL_CHAINS,
    OLLAMA_TAGS_URL,
    OLLAMA_URL,
    PRIMARY_MODEL,
    VISION_MODEL,
    WHISPER_CLOUD_MODEL,
    settings_manager,
)
from conversation_store import conversation_store
from memory_system import memory_manager
from tools import tool_registry

logger = structlog.get_logger(__name__)

_PAST_REF_RE = re.compile(
    r"\b(remember|earlier|before|last time|previously|we talked|you said|i told you|forgot|forget|past chat|yesterday|last week)\b",
    re.IGNORECASE,
)
_VISION_HINT_RE = re.compile(
    r"\b(my screen|on screen|look at (my |the )?(screen|monitor|desktop|window)|what('s| is) on my screen|screenshot|this image|attached image|this photo|display|monitor)\b",
    re.IGNORECASE,
)

# Domain packs for dynamic tool routing (slashes Groq prompt tokens by ~75% with ZERO capability loss!)
_DOMAIN_RULES: list[tuple[re.Pattern[str], set[str]]] = [
    (re.compile(r"\b(search|google|web|internet|online|latest|current|today|stock|price|news|headline|breaking|article|url|http|www|site|link|browse|research|deep dive|weather|forecast|temp|rain|youtube|youtu\.be|video|transcript|download|api|curl|fetch)\b", re.I),
     {"search_web", "deep_research", "read_webpage", "fetch_news", "get_weather", "get_youtube_transcript", "open_url", "download_file", "http_request"}),
    (re.compile(r"\b(file|folder|dir|directory|read|write|save|edit|replace|patch|move|rename|copy|delete|remove|trash|find|grep|search inside|pdf|docx|word|xlsx|excel|csv|json|index|ingest|kb|knowledge)\b", re.I),
     {"read_file", "write_file", "edit_file", "move_file", "copy_file", "delete_file", "create_directory", "search_files", "grep_files", "list_directory", "index_folder"}),
    (re.compile(r"\b(cpu|ram|memory usage|disk|storage|battery|ip|network|uptime|gpu|system|spec|diagnostic|telemetry|process|task manager|kill|close app|open|launch|start|app|window|focus|minimize|maximize|volume|mute|unmute|sound|audio|brightness|dim|lock|sleep|recycle bin|powershell|cmd|shell|command|terminal|run)\b", re.I),
     {"get_system_info", "list_processes", "kill_process", "list_windows", "focus_window", "window_action", "control_system", "execute_command"}),
    (re.compile(r"\b(screen|screenshot|capture|monitor|look at|image|photo|picture|clipboard|paste|type text|click|mouse|hotkey|shortcut|press)\b", re.I),
     {"take_screenshot", "inspect_screen", "inspect_image", "get_clipboard", "set_clipboard", "type_text", "click_screen", "press_hotkey"}),
    (re.compile(r"\b(remember|memory|memories|memorize|recall|forget|know about me|my name|my favorite|prefer|profile|codename|fact|graph|entity|relation|connected|past chat|earlier|last time|history)\b", re.I),
     {"add_memory", "search_memory", "update_memory", "forget_memory", "list_memories", "search_past_chats", "graph_remember", "graph_query"}),
    (re.compile(r"\b(python|script|eval|git|commit|push|branch|diff|repo|math|calc|calculate|sqrt|sin|cos|log|factorial|equation|convert|time|date|clock|secret|password|vault|credential)\b", re.I),
     {"execute_python", "git_operation", "calculate", "get_datetime", "manage_secret"}),
    (re.compile(r"\b(task|todo|to-do|remind|reminder|alarm|timer|schedule|agenda|complete|due|minute|hour|tomorrow)\b", re.I),
     {"create_task", "list_tasks", "complete_task", "delete_task", "create_reminder", "list_reminders", "delete_reminder", "get_datetime"}),
]

_CORE_TOOLS = {"search_web", "execute_command", "add_memory", "search_memory", "get_system_info"}
_MAX_ROUTED_TOOLS = 14


def _compact_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Strip verbose descriptions and allow null on optional params (prevents gpt-oss 400 errors!)."""
    fn = schema["function"]
    required = set(fn["parameters"].get("required", []))
    props = {}
    for k, v in fn["parameters"].get("properties", {}).items():
        nv = {pk: pv for pk, pv in v.items() if pk != "description"}
        if k not in required and isinstance(nv.get("type"), str) and "enum" not in nv:
            nv["type"] = [nv["type"], "null"]
        props[k] = nv
    return {
        "type": "function",
        "function": {
            "name": fn["name"],
            "description": fn["description"][:110],
            "parameters": {
                "type": "object",
                "properties": props,
                "required": list(required),
            },
        },
    }


def _select_tools_for_query(text: str, all_schemas: list[dict[str, Any]]) -> list[dict[str, Any]]:
    ordered: list[str] = list(_CORE_TOOLS)
    seen: set[str] = set(_CORE_TOOLS)
    for rx, names in _DOMAIN_RULES:
        if rx.search(text):
            for n in sorted(names):
                if n not in seen:
                    seen.add(n)
                    ordered.append(n)
    # Also include any tool whose exact name or main noun appears in the prompt
    t_low = text.lower()
    for s in all_schemas:
        fn_name = s["function"]["name"]
        if fn_name not in seen and fn_name.replace("_", " ") in t_low:
            seen.add(fn_name)
            ordered.append(fn_name)
    chosen = set(ordered[:_MAX_ROUTED_TOOLS])
    return [_compact_schema(s) for s in all_schemas if s["function"]["name"] in chosen]


def _parse_retry_after(body: str) -> float:
    m = re.search(r"try again in\s+([0-9.]+)\s*(ms|s)", body, re.IGNORECASE)
    if not m:
        return 0.0
    val = float(m.group(1))
    return (val / 1000.0) if m.group(2).lower() == "ms" else val


_CONSOLIDATION_PROMPT = (
    "Extract durable long-term facts & graph triples from this turn (skip small talk, one-off searches, secrets).\n"
    'Return JSON only: {"memories":[{"text":"...","category":"identity|preference|fact|project|person|instruction","importance":1-10,"pinned":false}],"relations":[{"source":"...","relation":"snake_case","target":"..."}]}'
)

_COMPACTION_PROMPT = """Update this running conversation summary concisely and accurately.
Preserve ALL specific facts, decisions, file paths, code changes, user preferences, names, open problems, and commitments.
Keep it under 280 words in tight bullet points. Do NOT invent anything."""


def _extract_json_obj(raw: str) -> dict[str, Any]:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE | re.MULTILINE).strip()
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        m = re.search(r"\{[\s\S]*\}", s)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else {}
            except Exception:
                pass
    return {}


class LLMService:
    """Self-healing hybrid LLM client across Groq Cloud, LM Studio, and Ollama."""

    @staticmethod
    def _headers() -> dict[str, str]:
        return {
            "Authorization": f"Bearer {GROQ_API_KEY}",
            "Content-Type": "application/json",
            "User-Agent": "Astryx-Omega/5.0",
        }

    @classmethod
    async def check_providers(cls) -> dict[str, Any]:
        status: dict[str, Any] = {
            "groq": {"available": bool(GROQ_API_KEY) and not settings_manager.get("local_only", False), "models": [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL]},
            "lm_studio": {"available": False, "models": []},
            "ollama": {"available": False, "models": []},
        }
        timeout = aiohttp.ClientTimeout(total=0.8, connect=0.4)

        async def _probe(url: str, key: str, extractor) -> None:
            try:
                async with aiohttp.ClientSession(timeout=timeout) as session:
                    async with session.get(url) as r:
                        if r.status == 200:
                            data = await r.json()
                            status[key] = {"available": True, "models": extractor(data)}
            except Exception:
                pass

        await asyncio.gather(
            _probe(LM_STUDIO_MODELS_URL, "lm_studio", lambda d: [m["id"] for m in d.get("data", [])]),
            _probe(OLLAMA_TAGS_URL, "ollama", lambda d: [m["name"] for m in d.get("models", [])]),
        )
        return status

    @classmethod
    async def complete(
        cls,
        messages: list[dict[str, Any]],
        *,
        mode: str = "omega",
        tools: list[dict[str, Any]] | None = None,
        temperature: float = 0.3,
        max_tokens: int = 2048,
        force_model: str | None = None,
        require_vision: bool = False,
        reasoning_effort: str | None = None,
    ) -> dict[str, Any]:
        """Call best available model with automatic multi-provider failover."""
        local_only = bool(settings_manager.get("local_only", False)) or mode == "local"
        eff = reasoning_effort or settings_manager.get("reasoning_effort", "medium")
        errors: list[str] = []

        # 1. Groq Cloud
        if not local_only and GROQ_API_KEY:
            if require_vision:
                chain = [VISION_MODEL]
            elif force_model:
                chain = [force_model] + [m for m in MODE_MODEL_CHAINS.get(mode, [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL]) if m != force_model]
            else:
                chain = list(MODE_MODEL_CHAINS.get(mode, [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL]))

            for model in chain:
                payload: dict[str, Any] = {
                    "model": model,
                    "messages": messages,
                    "temperature": temperature,
                    "max_tokens": max_tokens,
                    "stream": False,
                }
                if tools and not require_vision:
                    payload["tools"] = tools
                    payload["tool_choice"] = "auto"
                if model.startswith("openai/gpt-oss") and eff in ("low", "medium", "high"):
                    payload["reasoning_effort"] = eff

                timeout = aiohttp.ClientTimeout(total=60, connect=6)
                try:
                    async with aiohttp.ClientSession(timeout=timeout) as session:
                        async with session.post(GROQ_URL, json=payload, headers=cls._headers()) as resp:
                            if resp.status == 200:
                                data = await resp.json()
                                msg = data["choices"][0]["message"]
                                msg["_model"] = model
                                return msg
                            body = (await resp.text())[:360]
                            errors.append(f"{model}:{resp.status}")
                            logger.warning("groq_http_error", model=model, status=resp.status, body=body)
                            if resp.status == 429:
                                wait_s = _parse_retry_after(body)
                                # If this is the last Groq model and wait is short, wait & retry once!
                                if model == chain[-1] and 0 < wait_s <= 8.0:
                                    await asyncio.sleep(min(wait_s + 0.3, 8.5))
                                    async with session.post(GROQ_URL, json=payload, headers=cls._headers()) as retry_resp:
                                        if retry_resp.status == 200:
                                            rdata = await retry_resp.json()
                                            rmsg = rdata["choices"][0]["message"]
                                            rmsg["_model"] = model
                                            return rmsg
                                else:
                                    await asyncio.sleep(0.25)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    errors.append(f"{model}:{type(e).__name__}")
                    logger.warning("groq_call_failed", model=model, error=str(e))

        # 2. Local LM Studio
        if not require_vision:
            lm_res = await cls._call_openai_compat(LM_STUDIO_URL, None, messages, tools, temperature, min(max_tokens, 2048))
            if "error" not in lm_res:
                lm_res["_model"] = "lm_studio"
                return lm_res
            errors.append(lm_res["error"])

        # 3. Local Ollama
        if not require_vision:
            ol_res = await cls._call_openai_compat(OLLAMA_URL, "llama3.2", messages, tools, temperature, min(max_tokens, 2048))
            if "error" not in ol_res:
                ol_res["_model"] = "ollama"
                return ol_res
            errors.append(ol_res["error"])

        return {"error": f"All AI engines unreachable ({', '.join(errors[:4])}). Check Groq API key or start LM Studio / Ollama."}

    @classmethod
    async def _call_openai_compat(
        cls,
        url: str,
        model: str | None,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        temperature: float,
        max_tokens: int,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if model:
            payload["model"] = model
        if tools:
            payload["tools"] = tools
        timeout = aiohttp.ClientTimeout(total=60, connect=2.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, json=payload) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data["choices"][0]["message"]
                    return {"error": f"{url}:{resp.status}"}
        except asyncio.CancelledError:
            raise
        except Exception as e:
            return {"error": f"{url}:{type(e).__name__}"}

    @classmethod
    async def transcribe_groq(cls, audio_bytes: bytes, filename: str = "audio.webm") -> dict[str, str] | None:
        if not GROQ_API_KEY or settings_manager.get("local_only", False):
            return None
        form = aiohttp.FormData()
        form.add_field("file", audio_bytes, filename=filename, content_type="audio/webm")
        form.add_field("model", WHISPER_CLOUD_MODEL)
        form.add_field("response_format", "verbose_json")
        headers = {"Authorization": f"Bearer {GROQ_API_KEY}", "User-Agent": "Astryx-Omega/5.0"}
        timeout = aiohttp.ClientTimeout(total=20, connect=5)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(GROQ_AUDIO_URL, data=form, headers=headers) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return {
                            "text": (data.get("text") or "").strip(),
                            "language": (data.get("language") or "en").lower()[:2],
                            "engine": WHISPER_CLOUD_MODEL,
                        }
                    logger.warning("groq_stt_error", status=resp.status, body=(await resp.text())[:180])
        except Exception as e:
            logger.warning("groq_stt_failed", error=str(e))
        return None


class AIEngine:
    """Astryx Omega Autonomous Orchestrator."""

    def __init__(self, voice_engine):
        self.voice_engine = voice_engine
        self._whisper_model = None  # Lazy-loaded for instant server boot!
        self._active_tasks: set[asyncio.Task] = set()
        self._cancelled = False
        self._background_tasks: set[asyncio.Task] = set()

    def interrupt(self) -> None:
        """Immediately halt all active reasoning, LLM requests, and TTS playback."""
        self._cancelled = True
        for t in list(self._active_tasks):
            if not t.done():
                t.cancel()
        if self.voice_engine:
            self.voice_engine.stop()

    def _get_local_whisper(self):
        if self._whisper_model is None:
            try:
                from faster_whisper import WhisperModel
                logger.info("loading_local_whisper", model="base")
                self._whisper_model = WhisperModel("base", device="auto", compute_type="int8")
            except Exception as e:
                logger.error("local_whisper_load_failed", error=str(e))
                return None
        return self._whisper_model

    async def transcribe_audio(self, audio_bytes: bytes, filename: str = "audio.webm") -> dict[str, str]:
        pref = settings_manager.get("whisper_engine", "auto")
        if pref in ("auto", "groq"):
            cloud = await LLMService.transcribe_groq(audio_bytes, filename=filename)
            if cloud and cloud.get("text"):
                return cloud
            if pref == "groq":
                return {"text": "", "language": "en", "engine": "groq_failed"}

        # Local faster-whisper fallback
        return await asyncio.to_thread(self._transcribe_local_sync, audio_bytes)

    def _transcribe_local_sync(self, audio_bytes: bytes) -> dict[str, str]:
        model = self._get_local_whisper()
        if not model:
            return {"text": "", "language": "en", "engine": "none"}
        temp_path = ""
        try:
            with tempfile.NamedTemporaryFile(suffix=".webm", delete=False) as f:
                f.write(audio_bytes)
                temp_path = f.name
            segments, info = model.transcribe(temp_path, beam_size=1)
            text = " ".join(s.text for s in segments).strip()
            return {"text": text, "language": getattr(info, "language", "en") or "en", "engine": "faster-whisper"}
        except Exception as e:
            logger.error("local_stt_error", error=str(e))
            return {"text": "", "language": "en", "engine": "error"}
        finally:
            if temp_path:
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

    async def _send(self, websocket, payload: dict[str, Any]) -> None:
        if websocket is None:
            return
        try:
            await websocket.send_json(payload)
        except Exception:
            pass

    async def handle_audio_chunk(self, base64_audio: str, websocket, conv_id: str | None = None, mode: str | None = None) -> None:
        await self._send(websocket, {"type": "status", "payload": "thinking"})
        try:
            audio_bytes = base64.b64decode(base64_audio)
            res = await self.transcribe_audio(audio_bytes)
            text = res.get("text", "").strip()
            lang = res.get("language", "en")
            if text:
                logger.info("speech_recognized", text=text[:120], lang=lang, engine=res.get("engine"))
                await self._send(websocket, {"type": "transcription", "payload": {"text": text, "lang": lang, "engine": res.get("engine")}})
                await self.process_text_and_respond(text, lang, websocket, conv_id=conv_id, mode=mode)
            else:
                await self._send(websocket, {"type": "status", "payload": "idle"})
        except Exception as e:
            logger.error("audio_chunk_error", error=str(e))
            await self._send(websocket, {"type": "error", "payload": f"Audio error: {e}"})
            await self._send(websocket, {"type": "status", "payload": "idle"})

    # ═══════════════════════════════════════════════════════════════════
    #  SYSTEM PROMPT + HYPER-MEMORY ASSEMBLY
    # ═══════════════════════════════════════════════════════════════════

    def _build_system_prompt(self, user_text: str, detected_lang: str, conv_id: str, rolling_summary: str) -> str:
        now = datetime.now().astimezone()
        user_name = settings_manager.get("user_name", "").strip()
        custom = settings_manager.get("custom_instructions", "").strip()
        safe_del = "Recycle Bin (safe)" if settings_manager.get("safe_delete", True) else "permanent delete"

        parts = [
            "You are ASTRYX OMEGA (Mark V) — a hyper-intelligent, sovereign autonomous AI personal assistant engineered with full Windows computer access, live real-time web & deep research intelligence, multimodal screen vision, persistent Hyper-Memory Second Brain, Knowledge Graph, task/reminder scheduler, and multi-agent Swarm cognition.",
            f"CURRENT CONTEXT:\n• Local Date/Time: {now.strftime('%A, %B %d, %Y %H:%M:%S %Z')}\n• OS: {platform.system()} {platform.release()} ({platform.machine()})\n• Active Mode: {settings_manager.get('mode', 'omega').upper()} | Delete Mode: {safe_del}\n• Respond in language: {detected_lang} (match the user's language naturally).",
        ]
        if user_name:
            parts.append(f"USER IDENTITY: Address the user naturally as {user_name} when appropriate.")
        if custom:
            parts.append(f"PERMANENT USER INSTRUCTIONS:\n{custom}")

        # 1. Inject Second Brain (Pinned + Hybrid RRF + Knowledge Graph)
        mem_ctx = memory_manager.build_memory_context(user_text, n_recalled=7)
        if mem_ctx:
            parts.append(mem_ctx)

        # 2. Inject cross-session chat matches when user references earlier chats
        if _PAST_REF_RE.search(user_text):
            past_hits = conversation_store.search_past_conversations(user_text, exclude_conv_id=conv_id, limit=5)
            if past_hits:
                lines = [f"• [{h['created_at'][:10]} | {h['title']} | {h['role']}] {h['content'][:220]}" for h in past_hits]
                parts.append("MATCHING EXCERPTS FROM PREVIOUS CONVERSATIONS:\n" + "\n".join(lines))

        # 3. Inject rolling episodic summary of older turns in THIS thread
        if rolling_summary:
            parts.append(f"SUMMARY OF EARLIER TURNS IN THIS CONVERSATION:\n{rolling_summary}")

        # 4. Inject open tasks & reminders
        agenda = conversation_store.build_agenda_context()
        if agenda:
            parts.append(agenda)

        parts.append(
            "OPERATING DOCTRINE:\n"
            "• Never hallucinate facts, file contents, command outputs, or live news — ALWAYS invoke your tools to verify.\n"
            "• When a task takes multiple steps (research -> inspect -> build -> test -> report), chain tools relentlessly until done.\n"
            "• When the user shares personal facts, preferences, rules, project details, or asks you to remember something, call `add_memory` (set `pinned=true` for core identity/rules) and/or `graph_remember` immediately.\n"
            "• When asked what you know or remember about them, check `list_memories` / `search_memory` / `search_past_chats` before saying you don't know.\n"
            "• Be crisp, razor-sharp, brilliant, proactive, honest about errors, and genuinely super-helpful. Format answers cleanly in Markdown with code blocks when showing code."
        )
        return "\n\n".join(parts)

    def _build_history_messages(self, recent_msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        for m in recent_msgs:
            role = m.get("role", "user")
            if role not in ("user", "assistant"):
                continue
            content = (m.get("content") or "").strip()
            if not content:
                continue
            # Trim very long historical assistant answers to preserve token budget
            if len(content) > 2200:
                content = content[:1900] + "\n...[trimmed]..."
            out.append({"role": role, "content": content})
        return out

    # ═══════════════════════════════════════════════════════════════════
    #  MAIN CONVERSATION TURN (ReAct + Vision + Swarm)
    # ═══════════════════════════════════════════════════════════════════

    async def process_text_and_respond(
        self,
        text: str,
        detected_lang: str = "en",
        websocket=None,
        *,
        conv_id: str | None = None,
        mode: str | None = None,
        attachments: list[dict[str, Any]] | None = None,
    ) -> str:
        task = asyncio.current_task()
        if task:
            self._active_tasks.add(task)
        self._cancelled = False
        t0 = time.perf_counter()

        try:
            active_mode = (mode or settings_manager.get("mode", "omega")).lower()
            raw_text = text.strip()

            # Slash command routing
            if raw_text.startswith("/swarm "):
                active_mode = "swarm"
                raw_text = raw_text[7:].strip()
            elif raw_text.startswith("/omega "):
                active_mode = "omega"
                raw_text = raw_text[7:].strip()
            elif raw_text.startswith("/turbo "):
                active_mode = "turbo"
                raw_text = raw_text[7:].strip()
            elif raw_text.startswith("/local "):
                active_mode = "local"
                raw_text = raw_text[7:].strip()
            elif raw_text.startswith("/screen"):
                q = raw_text[7:].strip() or "Analyze what is currently visible on my screen and help me with anything notable."
                raw_text = f"Call inspect_screen to look at my monitor and answer: {q}"
                active_mode = "vision" if active_mode == "local" else active_mode
            elif raw_text.startswith("/research "):
                raw_text = f"Run deep_research on: {raw_text[10:].strip()}. Cross-reference multiple sources and present a structured, cited executive dossier."

            # Ensure persistent conversation thread exists
            conv = conversation_store.ensure_conversation(conv_id, mode=active_mode)
            cid = conv["id"]

            # Load history BEFORE inserting current message
            rolling_summary, recent_msgs = conversation_store.get_context_window(cid, max_messages=22)

            # Save user message immediately to persistent SQLite + FTS5
            user_att_meta = [{"name": a.get("name", "file"), "kind": a.get("kind", "file")} for a in (attachments or [])]
            conversation_store.add_message(cid, "user", text, attachments=user_att_meta)
            await self._send(websocket, {"type": "conversation_updated", "payload": conversation_store.get_conversation(cid)})

            # Handle Swarm Mode directly
            if active_mode == "swarm":
                reply = await self._run_swarm(raw_text, detected_lang, cid, rolling_summary, recent_msgs, websocket)
                latency = int((time.perf_counter() - t0) * 1000)
                conversation_store.add_message(cid, "assistant", reply, model=f"swarm:{PRIMARY_MODEL}", latency_ms=latency)
                await self._send(websocket, {"type": "conversation_updated", "payload": conversation_store.get_conversation(cid)})
                self._spawn_background(self._post_turn_memory(cid, text, reply, websocket))
                await self._speak_if_enabled(reply, detected_lang, websocket)
                return reply

            # Standard / Omega / Turbo / Vision / Local ReAct Engine
            await self._send(websocket, {"type": "status", "payload": "thinking"})

            system_prompt = self._build_system_prompt(raw_text, detected_lang, cid, rolling_summary)
            messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
            messages.extend(self._build_history_messages(recent_msgs))

            # Build current user turn (multimodal if images attached!)
            image_urls: list[str] = []
            text_extras: list[str] = []
            for att in (attachments or []):
                if att.get("kind") == "image" and att.get("data_url"):
                    image_urls.append(att["data_url"])
                elif att.get("content_text"):
                    text_extras.append(f"[Attached file: {att.get('name', 'file')}]\n{att['content_text'][:5000]}")

            full_user_text = raw_text + ("\n\n" + "\n\n".join(text_extras) if text_extras else "")
            if image_urls:
                user_content: Any = [{"type": "text", "text": full_user_text}]
                for url in image_urls:
                    user_content.append({"type": "image_url", "image_url": {"url": url}})
                messages.append({"role": "user", "content": user_content})
            else:
                messages.append({"role": "user", "content": full_user_text})

            # If user attached images, analyze with Vision model first so tools stay available cleanly
            vision_only_turn = bool(image_urls)
            if active_mode == "auto" and _VISION_HINT_RE.search(raw_text) and not image_urls:
                full_user_text += "\n(Tip: you have the inspect_screen tool to view the user's monitor.)"
                messages[-1] = {"role": "user", "content": full_user_text}

            max_steps = max(4, min(25, int(settings_manager.get("max_tool_steps", 16))))
            tool_events: list[dict[str, Any]] = []
            reasoning_parts: list[str] = []
            used_model = ""
            final_reply = ""
            pending_vision_analysis = False

            schemas = None if vision_only_turn else _select_tools_for_query(raw_text, tool_registry.get_tool_schemas())
            tool_names_note = ", ".join(s["function"]["name"] for s in (schemas or []))
            if tool_names_note:
                messages[0]["content"] += f"\n\nACTIVE TOOLS THIS TURN: {tool_names_note}"

            for step in range(max_steps):
                if self._cancelled:
                    raise asyncio.CancelledError()

                msg = await LLMService.complete(
                    messages,
                    mode=active_mode,
                    tools=None if pending_vision_analysis else schemas,
                    temperature=0.25 if (not pending_vision_analysis and step < max_steps - 1) else 0.5,
                    max_tokens=2400,
                    require_vision=vision_only_turn or pending_vision_analysis,
                )

                if "error" in msg:
                    final_reply = msg["error"]
                    await self._send(websocket, {"type": "error", "payload": final_reply})
                    break

                used_model = msg.pop("_model", used_model)
                pending_vision_analysis = False
                vision_only_turn = False

                reason = (msg.get("reasoning") or "").strip()
                if reason:
                    reasoning_parts.append(reason)
                    await self._send(websocket, {"type": "reasoning", "payload": {"step": step + 1, "text": reason[:1200], "model": used_model}})

                tool_calls = msg.get("tool_calls")
                # Strip non-standard fields before appending back to OpenAI message history
                assistant_record: dict[str, Any] = {"role": "assistant", "content": msg.get("content") or ""}
                if tool_calls:
                    assistant_record["tool_calls"] = tool_calls
                messages.append(assistant_record)

                if not tool_calls:
                    final_reply = (msg.get("content") or "").strip() or "Directive completed."
                    break

                # Execute ALL tool calls in this step IN PARALLEL (non-blocking!)
                await self._send(websocket, {"type": "status", "payload": "tool"})
                parsed_calls: list[tuple[dict[str, Any], str, dict[str, Any]]] = []
                for tc in tool_calls:
                    fn = tc.get("function", {})
                    fname = fn.get("name", "")
                    raw_args = fn.get("arguments", "{}")
                    try:
                        fargs = json.loads(raw_args) if isinstance(raw_args, str) else (raw_args or {})
                    except Exception:
                        fargs = {}
                    parsed_calls.append((tc, fname, fargs))
                    await self._send(websocket, {"type": "tool_call", "payload": {"id": tc.get("id", ""), "tool": fname, "args": fargs, "step": step + 1}})

                results = await asyncio.gather(
                    *(asyncio.to_thread(tool_registry.execute_tool_rich, fname, fargs) for _, fname, fargs in parsed_calls)
                )

                vision_images_from_tools: list[str] = []
                for (tc, fname, fargs), res in zip(parsed_calls, results):
                    call_id = tc.get("id", f"call_{int(time.time() * 1000)}")
                    tool_events.append({
                        "id": call_id,
                        "tool": fname,
                        "args": fargs,
                        "result": res["text"][:1600],
                        "duration_ms": res["duration_ms"],
                        "status": res["status"],
                    })
                    await self._send(websocket, {
                        "type": "tool_result",
                        "payload": {
                            "id": call_id,
                            "tool": fname,
                            "result": res["text"][:2000],
                            "duration_ms": res["duration_ms"],
                            "status": res["status"],
                            "image": res["images"][0] if res["images"] else None,
                        },
                    })
                    messages.append({
                        "role": "tool",
                        "tool_call_id": call_id,
                        "name": fname,
                        "content": res["text"],
                    })
                    if res["images"]:
                        vision_images_from_tools.extend(res["images"])

                if vision_images_from_tools:
                    # Feed captured images cleanly in a user message for Groq Vision compatibility
                    img_msg_content: list[dict[str, Any]] = [
                        {"type": "text", "text": f"Here is the captured image/screen from the tool call above. Answer the user's request carefully: {raw_text}"}
                    ]
                    for img_url in vision_images_from_tools[:2]:
                        img_msg_content.append({"type": "image_url", "image_url": {"url": img_url}})
                    messages.append({"role": "user", "content": img_msg_content})
                    pending_vision_analysis = True

                await self._send(websocket, {"type": "status", "payload": "thinking"})
            else:
                final_reply = "I executed the maximum autonomous reasoning steps and completed the core operations shown above. Ask me to continue if you want me to go further."

            # Stream final answer smoothly to the HUD
            await self._emit_reply(final_reply, used_model, reasoning_parts, tool_events, cid, t0, websocket)

            # Background auto-consolidation & rolling compaction (zero latency!)
            already_saved_mem = any(te["tool"] in ("add_memory", "update_memory") for te in tool_events)
            self._spawn_background(self._post_turn_memory(cid, text, final_reply, websocket, skip_consolidate=already_saved_mem))

            # Speak response (waits accurately before returning to idle)
            await self._speak_if_enabled(final_reply, detected_lang, websocket)
            return final_reply

        except asyncio.CancelledError:
            await self._send(websocket, {"type": "stopped", "payload": "Generation stopped."})
            await self._send(websocket, {"type": "status", "payload": "idle"})
            return ""
        except Exception as e:
            logger.error("process_text_error", error=str(e))
            err = f"Internal neural error: {e}"
            await self._send(websocket, {"type": "error", "payload": err})
            await self._send(websocket, {"type": "status", "payload": "idle"})
            return err
        finally:
            if task:
                self._active_tasks.discard(task)

    async def _emit_reply(
        self,
        reply: str,
        model: str,
        reasoning_parts: list[str],
        tool_events: list[dict[str, Any]],
        conv_id: str,
        t0: float,
        websocket,
    ) -> None:
        latency_ms = int((time.perf_counter() - t0) * 1000)
        # Fast chunk emission for crisp live rendering
        chunk_size = 18
        for i in range(0, len(reply), chunk_size):
            if self._cancelled:
                break
            await self._send(websocket, {"type": "reply_chunk", "payload": reply[i:i + chunk_size]})
            await asyncio.sleep(0.004)

        saved_msg = conversation_store.add_message(
            conv_id,
            "assistant",
            reply,
            reasoning="\n\n---\n\n".join(reasoning_parts),
            tool_events=tool_events,
            model=model,
            latency_ms=latency_ms,
        )
        await self._send(websocket, {
            "type": "reply",
            "payload": {
                "id": saved_msg["id"],
                "conversation_id": conv_id,
                "text": reply,
                "model": model,
                "latency_ms": latency_ms,
                "reasoning": saved_msg["reasoning"],
                "tool_events": tool_events,
                "created_at": saved_msg["created_at"],
            },
        })
        await self._send(websocket, {"type": "conversation_updated", "payload": conversation_store.get_conversation(conv_id)})

    async def _speak_if_enabled(self, text: str, language: str, websocket) -> None:
        if not self.voice_engine or not settings_manager.get("tts_enabled", True) or self._cancelled:
            await self._send(websocket, {"type": "status", "payload": "idle"})
            return
        try:
            await self.voice_engine.speak_text(text, language=language, websocket=websocket)
        except asyncio.CancelledError:
            self.voice_engine.stop()
            raise
        except Exception as e:
            logger.warning("speak_error", error=str(e))
            await self._send(websocket, {"type": "status", "payload": "idle"})

    # ═══════════════════════════════════════════════════════════════════
    #  MULTI-AGENT SWARM ORCHESTRATOR
    # ═══════════════════════════════════════════════════════════════════

    async def _run_swarm(
        self,
        goal: str,
        lang: str,
        conv_id: str,
        rolling_summary: str,
        recent_msgs: list[dict[str, Any]],
        websocket,
    ) -> str:
        await self._send(websocket, {"type": "status", "payload": "swarm"})
        mem_ctx = memory_manager.build_memory_context(goal, n_recalled=5)

        # Phase 1: Planner creates 3 distinct specialist assignments
        plan_msg = await LLMService.complete(
            [
                {"role": "system", "content": (
                    "You are the ASTRYX SWARM COMMANDER. Decompose the user's goal into 3 complementary parallel specialist roles "
                    "(e.g. 'Web Intelligence Analyst', 'Lead Systems Architect', 'Critical Risk & Verification Officer'). "
                    "Set needs_web=true if live online data/facts are helpful. "
                    'Return ONLY valid JSON: {"agents":[{"name":"...","focus":"...","needs_web":true}]}'
                )},
                {"role": "user", "content": f"Goal: {goal}\n\nKnown context:\n{mem_ctx[:1000]}"},
            ],
            mode="omega",
            temperature=0.2,
            max_tokens=600,
        )
        plan = _extract_json_obj(plan_msg.get("content", ""))
        agents = plan.get("agents")
        if not isinstance(agents, list) or len(agents) < 2:
            agents = [
                {"name": "Live Intelligence Analyst", "focus": f"Gather verified current facts and external insights for: {goal}", "needs_web": True},
                {"name": "Chief Architect & Strategist", "focus": f"Design the optimal, detailed solution/plan for: {goal}", "needs_web": False},
                {"name": "Critical Reviewer & Optimizer", "focus": f"Find blind spots, edge cases, pitfalls, and high-leverage upgrades for: {goal}", "needs_web": False},
            ]
        agents = agents[:3]

        await self._send(websocket, {"type": "reasoning", "payload": {"step": 1, "model": "swarm-commander", "text": "Deploying Swarm:\n" + "\n".join(f"• {a['name']}: {a['focus']}" for a in agents)}})

        # Phase 2: Execute specialists in parallel
        web_tools = tool_registry.get_tool_schemas(subset={"search_web", "fetch_news", "read_webpage", "search_memory"})

        async def _run_agent(idx: int, spec: dict[str, Any]) -> dict[str, str]:
            name = spec.get("name", f"Agent-{idx + 1}")
            focus = spec.get("focus", goal)
            needs_web = bool(spec.get("needs_web", False))
            await self._send(websocket, {"type": "tool_call", "payload": {"id": f"swarm_{idx}", "tool": f"SWARM: {name}", "args": {"focus": focus[:180]}}})
            msgs: list[dict[str, Any]] = [
                {"role": "system", "content": f"You are {name}, an elite specialist in the Astryx Swarm. Produce crisp, evidence-backed, high-signal analysis.\n{mem_ctx[:800]}"},
                {"role": "user", "content": f"Mission: {goal}\nYour specific lens: {focus}"},
            ]
            t0 = time.perf_counter()
            if needs_web:
                for _ in range(3):
                    r = await LLMService.complete(msgs, mode="turbo", tools=web_tools, temperature=0.2, max_tokens=1000)
                    tcs = r.get("tool_calls")
                    msgs.append({"role": "assistant", "content": r.get("content") or "", **({"tool_calls": tcs} if tcs else {})})
                    if not tcs:
                        out = r.get("content") or ""
                        break
                    for tc in tcs:
                        fn = tc.get("function", {})
                        try:
                            args = json.loads(fn.get("arguments", "{}"))
                        except Exception:
                            args = {}
                        tres = await asyncio.to_thread(tool_registry.execute_tool, fn.get("name", ""), args)
                        msgs.append({"role": "tool", "tool_call_id": tc.get("id", "c"), "name": fn.get("name", ""), "content": tres[:4500]})
                else:
                    r = await LLMService.complete(msgs, mode="turbo", temperature=0.3, max_tokens=1000)
                    out = r.get("content") or ""
            else:
                r = await LLMService.complete(msgs, mode="omega", temperature=0.4, max_tokens=1100)
                out = r.get("content") or ""
            dur = int((time.perf_counter() - t0) * 1000)
            await self._send(websocket, {"type": "tool_result", "payload": {"id": f"swarm_{idx}", "tool": f"SWARM: {name}", "result": out[:1200], "duration_ms": dur, "status": "ok"}})
            return {"name": name, "output": out}

        reports = await asyncio.gather(*(_run_agent(i, a) for i, a in enumerate(agents)))

        # Phase 3: Master Synthesis
        synthesis_input = "\n\n".join(f"### Specialist Report: {rep['name']}\n{rep['output']}" for rep in reports)
        synth = await LLMService.complete(
            [
                {"role": "system", "content": f"You are ASTRYX OMEGA Swarm Synthesizer. Merge all specialist reports into ONE authoritative, crystal-clear, verified, actionable masterpiece. Resolve contradictions, cite sources, and respond in {lang}."},
                {"role": "user", "content": f"Original Mission: {goal}\n\n{synthesis_input}"},
            ],
            mode="omega",
            temperature=0.35,
            max_tokens=2600,
        )
        final = (synth.get("content") or synthesis_input).strip()
        for i in range(0, len(final), 20):
            await self._send(websocket, {"type": "reply_chunk", "payload": final[i:i + 20]})
            await asyncio.sleep(0.004)
        await self._send(websocket, {"type": "reply", "payload": {"conversation_id": conv_id, "text": final, "model": "swarm:gpt-oss-120b"}})
        return final

    # ═══════════════════════════════════════════════════════════════════
    #  BACKGROUND AUTO-MEMORY CONSOLIDATION & ROLLING COMPACTION
    # ═══════════════════════════════════════════════════════════════════

    def _spawn_background(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._background_tasks.add(t)
        t.add_done_callback(self._background_tasks.discard)

    async def _post_turn_memory(self, conv_id: str, user_text: str, assistant_reply: str, websocket, skip_consolidate: bool = False) -> None:
        try:
            if not skip_consolidate and settings_manager.get("auto_memory", True) and len(user_text.strip()) >= 12:
                await self._auto_consolidate(user_text, assistant_reply, websocket)
            if settings_manager.get("auto_compaction", True):
                await self._maybe_compact(conv_id)
        except Exception as e:
            logger.warning("post_turn_memory_error", error=str(e))

    async def _auto_consolidate(self, user_text: str, assistant_reply: str, websocket) -> list[str]:
        res = await LLMService.complete(
            [
                {"role": "system", "content": _CONSOLIDATION_PROMPT},
                {"role": "user", "content": f"User said:\n{user_text[:1500]}\n\nAssistant replied:\n{assistant_reply[:800]}"},
            ],
            force_model=FALLBACK_MODEL,
            temperature=0.0,
            max_tokens=500,
            reasoning_effort="low",
        )
        data = _extract_json_obj(res.get("content", ""))
        saved_labels: list[str] = []

        for item in (data.get("memories") or [])[:5]:
            if not isinstance(item, dict) or not item.get("text"):
                continue
            txt = str(item["text"]).strip()
            if len(txt) < 6 or "gsk_" in txt or "sk-" in txt or "password" in txt.lower():
                continue
            out = memory_manager.add_memory(
                txt,
                category=str(item.get("category", "fact")),
                importance=int(item.get("importance", 6)),
                pinned=bool(item.get("pinned", False)),
                source="auto_consolidation",
            )
            if out.get("status") == "created":
                saved_labels.append(txt)

        for rel in (data.get("relations") or [])[:5]:
            if isinstance(rel, dict) and rel.get("source") and rel.get("relation") and rel.get("target"):
                memory_manager.add_relation(str(rel["source"]), str(rel["target"]), str(rel["relation"]))

        if saved_labels:
            logger.info("auto_memory_saved", count=len(saved_labels))
            await self._send(websocket, {"type": "memory_saved", "payload": {"items": saved_labels}})
        return saved_labels

    async def _maybe_compact(self, conv_id: str) -> None:
        batch_info = conversation_store.get_compaction_batch(conv_id, keep_recent=16, min_batch=8)
        if not batch_info:
            return
        existing_summary, batch, new_count = batch_info
        transcript = "\n".join(f"{m['role'].upper()}: {m['content'][:500]}" for m in batch)
        res = await LLMService.complete(
            [
                {"role": "system", "content": _COMPACTION_PROMPT},
                {"role": "user", "content": f"Existing summary:\n{existing_summary or '(none)'}\n\nNew messages to fold in:\n{transcript}"},
            ],
            force_model=FALLBACK_MODEL,
            temperature=0.1,
            max_tokens=450,
            reasoning_effort="low",
        )
        new_summary = (res.get("content") or "").strip()
        if new_summary:
            conversation_store.update_conversation(conv_id, summary=new_summary, summarized_count=new_count)
            logger.info("conversation_compacted", conv_id=conv_id, summarized_count=new_count)
