"""Astryx Omega Neural Voice Engine — Sanitized, Bilingual, Interruptible Studio TTS."""

from __future__ import annotations

import asyncio
import os
import re
import tempfile
import threading
from typing import Any

import edge_tts
import pygame
import structlog

from config import VOICE_PROFILES, settings_manager

logger = structlog.get_logger(__name__)

_MALAYALAM_RE = re.compile(r"[\u0D00-\u0D7F]")
_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_URL_RE = re.compile(r"https?://\S+")
_ABBREV_RE = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|vs|etc|e\.g|i\.e|Fig|No|Vol)\.", re.IGNORECASE)


def sanitize_for_speech(text: str, max_chars: int = 1200) -> str:
    """Turn rich Markdown AI output into crisp, natural, human-sounding speech."""
    if not text:
        return ""
    has_code = bool(_CODE_BLOCK_RE.search(text))
    s = _CODE_BLOCK_RE.sub(" (code shown on screen) ", text)
    s = _MD_LINK_RE.sub(r"\1", s)
    s = _URL_RE.sub("", s)
    # Remove table borders / headers / inline markdown symbols
    s = re.sub(r"\|[-:\s]+\|", " ", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"^[#>\-\*•]+\s*", "", s, flags=re.MULTILINE)
    s = re.sub(r"\*{1,3}|_{1,3}|~{2}", "", s)
    s = re.sub(r"[|◈⚡🌐💻📰🪟🌦️🧠📊⏰⚙️🎙️⏹🚀🔥✅❌⚠️•▸➔→—]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    if len(s) > max_chars:
        cut = s[:max_chars]
        last_dot = max(cut.rfind(". "), cut.rfind("! "), cut.rfind("? "))
        s = (cut[:last_dot + 1] if last_dot > 200 else cut) + " Full details are on your screen."
    elif has_code and "code shown on screen" not in s.lower():
        s += " The code is on your screen."
    return s.strip()


def split_sentences(text: str) -> list[str]:
    """Split speech into fluid chunks without breaking decimals, abbreviations, or filenames."""
    protected = _ABBREV_RE.sub(lambda m: m.group(0).replace(".", "<DOT>"), text)
    protected = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", protected)
    raw_parts = re.split(r"(?<=[.!?])\s+|\n+", protected)
    chunks: list[str] = []
    for part in raw_parts:
        clean = part.replace("<DOT>", ".").strip()
        if not clean:
            continue
        if len(clean) > 260:
            # Break very long sentences gently on commas/semicolons
            subs = re.split(r"(?<=[,;:])\s+", clean)
            buf = ""
            for sub in subs:
                if len(buf) + len(sub) < 220:
                    buf = f"{buf} {sub}".strip()
                else:
                    if buf:
                        chunks.append(buf)
                    buf = sub
            if buf:
                chunks.append(buf)
        else:
            chunks.append(clean)
    return chunks


class VoiceEngine:
    """Interruptible Microsoft Edge Neural TTS with voice profiles, rate/pitch, and bilingual routing."""

    def __init__(self):
        self._lock = threading.Lock()
        self._stop_flag = False
        self._speaking = False
        self.mixer_ready = False
        try:
            pygame.mixer.init()
            self.mixer_ready = True
        except Exception as e:
            logger.warning("pygame_mixer_init_failed", error=str(e))

    @property
    def is_speaking(self) -> bool:
        return self._speaking

    def stop(self) -> None:
        """Immediately barge-in / halt current speech synthesis and playback."""
        self._stop_flag = True
        if self.mixer_ready:
            try:
                with self._lock:
                    pygame.mixer.music.stop()
                    pygame.mixer.music.unload()
            except Exception:
                pass
        self._speaking = False

    def _pick_voice(self, sentence: str, language: str = "en") -> str:
        profile_key = str(settings_manager.get("voice_profile", "ryan")).lower()
        profile = VOICE_PROFILES.get(profile_key, VOICE_PROFILES["ryan"])
        # Auto-switch to Malayalam neural voice when Malayalam script or language is detected
        if _MALAYALAM_RE.search(sentence) or language == "ml":
            if profile_key in ("midhun", "sobhana"):
                return profile["id"]
            if profile_key in ("ava", "sonia", "neerja"):
                return VOICE_PROFILES["sobhana"]["id"]
            return VOICE_PROFILES["midhun"]["id"]
        return profile["id"]

    def _rate_pitch_args(self) -> tuple[str, str]:
        rate_val = max(-50, min(50, int(settings_manager.get("voice_rate", 4))))
        pitch_val = max(-20, min(20, int(settings_manager.get("voice_pitch", 0))))
        rate_str = f"{rate_val:+d}%"
        pitch_str = f"{pitch_val:+d}Hz"
        return rate_str, pitch_str

    async def _send(self, websocket, payload: dict[str, Any]) -> None:
        if websocket is None:
            return
        try:
            await websocket.send_json(payload)
        except Exception:
            pass

    async def _synthesize_chunk(self, text: str, voice: str) -> str | None:
        rate_str, pitch_str = self._rate_pitch_args()
        fd, temp_path = tempfile.mkstemp(suffix=".mp3")
        os.close(fd)
        try:
            comm = edge_tts.Communicate(text, voice, rate=rate_str, pitch=pitch_str)
            await comm.save(temp_path)
            return temp_path
        except Exception as e:
            logger.warning("tts_synthesis_error", error=str(e), voice=voice)
            try:
                os.remove(temp_path)
            except Exception:
                pass
            return None

    async def speak_text(self, text: str, language: str = "en", websocket=None) -> None:
        """Sanitize, prefetch next chunk while playing current chunk (zero gap!), and support instant stop."""
        cleaned = sanitize_for_speech(text)
        sentences = split_sentences(cleaned)
        if not sentences:
            await self._send(websocket, {"type": "status", "payload": "idle"})
            return

        # Stop any overlapping previous speech cleanly
        self.stop()
        self._stop_flag = False
        self._speaking = True
        await self._send(websocket, {"type": "status", "payload": "speaking"})
        await self._send(websocket, {"type": "voice_state", "payload": {"speaking": True}})

        # Prefetch pipeline: synthesize sentence N+1 while sentence N plays
        pending_files: list[str] = []
        try:
            next_task = asyncio.create_task(self._synthesize_chunk(sentences[0], self._pick_voice(sentences[0], language)))
            for idx in range(len(sentences)):
                if self._stop_flag:
                    next_task.cancel()
                    break
                audio_path = await next_task
                if idx + 1 < len(sentences) and not self._stop_flag:
                    nxt = sentences[idx + 1]
                    next_task = asyncio.create_task(self._synthesize_chunk(nxt, self._pick_voice(nxt, language)))
                else:
                    next_task = None

                if not audio_path or self._stop_flag:
                    if audio_path:
                        pending_files.append(audio_path)
                    continue

                pending_files.append(audio_path)
                if self.mixer_ready:
                    try:
                        with self._lock:
                            pygame.mixer.music.load(audio_path)
                            pygame.mixer.music.play()
                        while not self._stop_flag:
                            busy = False
                            with self._lock:
                                busy = bool(pygame.mixer.music.get_busy())
                            if not busy:
                                break
                            await asyncio.sleep(0.04)
                        with self._lock:
                            pygame.mixer.music.stop()
                            pygame.mixer.music.unload()
                    except Exception as e:
                        logger.warning("tts_playback_error", error=str(e))
                if next_task is None:
                    break
        except asyncio.CancelledError:
            self.stop()
            raise
        finally:
            self._speaking = False
            for fp in pending_files:
                try:
                    os.remove(fp)
                except Exception:
                    pass
            await self._send(websocket, {"type": "voice_state", "payload": {"speaking": False}})
            await self._send(websocket, {"type": "status", "payload": "idle"})

    async def speak(self, text: str, websocket=None, language: str = "en") -> None:
        await self.speak_text(text, language=language, websocket=websocket)
