"""Dictation Engine — Free Push-To-Talk & Hold-To-Dictate system for JARVIS-X.

Features:
- Ctrl+Alt+D toggles dictation in any app (registered by Electron); holding F9 works inside Astryx
- Transcribed by the voice engine (Malayalam and English)
- Automated clipboard & keyboard injection into any active desktop window (Word, Notepad, Browser, VS Code, Discord, etc.)
- Audio chime state notifications
"""

from __future__ import annotations

import asyncio
import os
import tempfile
import time
import wave
import structlog
from core.sound_effects import sound_effects

logger = structlog.get_logger(__name__)

# Attempt importing pynput / keyboard for global hotkeys
try:
    from pynput import keyboard
    PYNPUT_AVAILABLE = True
except ImportError:
    PYNPUT_AVAILABLE = False


class DictationEngine:
    def __init__(self):
        self.is_dictating = False
        self.dictation_hotkey = "f9"
        self._audio_chunks: list[bytes] = []
        self._listener_task = None
        self._whisper_model = None

    def start_dictation(self):
        """Begin audio accumulation for dictation mode."""
        if self.is_dictating:
            return
        self.is_dictating = True
        self._audio_chunks.clear()
        sound_effects.play("dictation_start")
        logger.info("Dictation mode started", hotkey=self.dictation_hotkey)

    def add_audio_chunk(self, chunk: bytes):
        """Add binary PCM audio data while dictating."""
        if self.is_dictating:
            self._audio_chunks.append(chunk)

    async def stop_dictation_and_paste(self, whisper_transcribe_fn=None) -> str:
        """Stop dictation, transcribe collected audio, paste text into active window."""
        if not self.is_dictating:
            return ""

        self.is_dictating = False
        sound_effects.play("dictation_stop")
        logger.info("Dictation stopped, transcribing...", total_chunks=len(self._audio_chunks))

        if not self._audio_chunks:
            return ""

        raw_pcm = b"".join(self._audio_chunks)
        self._audio_chunks.clear()

        # Save PCM to temp wav file
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp_file:
            temp_path = tmp_file.name

        try:
            with wave.open(temp_path, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(16000)
                wf.writeframes(raw_pcm)

            transcription = ""
            if whisper_transcribe_fn:
                transcription = await whisper_transcribe_fn(temp_path)
            else:
                # Fallback speech recognition
                transcription = await self._fallback_transcribe(temp_path)

            transcription = transcription.strip()
            if transcription:
                from core.dictation_history import dictation_history
                dictation_history.add_entry(transcription)
                logger.info("Dictation transcribed successfully", text=transcription)
                await self.paste_text_to_active_app(transcription)
                return transcription
        except Exception as err:
            logger.error("Dictation transcription error", error=str(err))
        finally:
            if os.path.exists(temp_path):
                try:
                    os.remove(temp_path)
                except Exception:
                    pass

        return ""

    async def paste_text_to_active_app(self, text: str):
        """Copies text to clipboard and simulates Ctrl+V to paste into active window."""
        def _do_paste():
            try:
                import pyautogui  # heavy (PIL, screenshot backends) — only load when pasting
                import pyperclip
                pyperclip.copy(text)
                # The hotkey's own Ctrl/Alt/Shift may still be held: Ctrl+Alt+V is not a paste
                if os.name == "nt":
                    import ctypes
                    deadline = time.monotonic() + 2
                    while time.monotonic() < deadline and any(
                            ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000 for vk in (0x10, 0x11, 0x12)):
                        time.sleep(0.03)
                time.sleep(0.05)
                pyautogui.hotkey('ctrl', 'v')
            except Exception as e:
                logger.error("Failed pasting text via hotkey", error=str(e))

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _do_paste)

    async def _fallback_transcribe(self, wav_path: str) -> str:
        """Fallback transcription using SpeechRecognition standard library if whisper is loading."""
        import speech_recognition as sr
        recognizer = sr.Recognizer()
        with sr.AudioFile(wav_path) as source:
            audio_data = recognizer.record(source)
            try:
                return recognizer.recognize_google(audio_data)
            except Exception:
                return ""


dictation_engine = DictationEngine()
