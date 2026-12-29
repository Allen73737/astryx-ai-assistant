"""Voice Engine — ASTRYX Voice System.

Features:
- Wake word detection ("Astryx") on VAD-segmented utterances from the browser
- "Astryx, <command>" in one breath runs the command immediately
- Clap detection (sudden loud sound) in browser
- Neural TTS via edge-tts (Malayalam, English, Hindi, Tamil voices), pipelined:
  each sentence is synthesized as soon as the LLM produces it, while earlier
  sentences are still playing, through one persistent player process
- Speech-to-text: Google ml-IN for Malayalam, Groq whisper-large-v3 for everything else, local fallback

Architecture:
- Audio capture happens in Electron renderer (Web Audio API / getUserMedia)
  because the Intel SST microphone driver is incompatible with PortAudio.
- Renderer segments speech with its own VAD and sends whole utterances via WebSocket.
- Backend handles STT, orchestration, and TTS.

State Machine:
- IDLE:         Not listening, mic should be fully muted
- LISTENING:    Wake word detection mode (audio_chunk processing)
- CONVERSATION: Active conversation mode (voice_command processing)
- SPEAKING:     TTS is generating/playing (ALL audio input rejected)
- COOLDOWN:     Post-speech buffer drain period (ALL audio input rejected)
"""

from __future__ import annotations

import asyncio
import base64
import io
import os
import re
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

import structlog

from api.websockets import ws_manager
from config import settings
from core.owner import owner
from core.sound_effects import sound_effects
from core.dictation_engine import dictation_engine

logger = structlog.get_logger(__name__)

# ── Constants ──
COOLDOWN_SECONDS = 0.4          # Seconds after TTS ends before accepting audio
ACTIVATION_COOLDOWN = 3.0       # Min seconds between activations to prevent loops
OWNER_RECENT_S = 60        # words too short to judge count as the owner's this long after they were recognised
REFUSE_EVERY_S = 20        # don't answer every sentence of a stranger's conversation
NAME_ONLY_S = 2.3          # a segment this short (0.9 s of it silence) holds no more than "Hey Astryx"
VAD_SENSITIVITY_DEFAULT = 3     # Default VAD threshold (1=most sensitive, 10=most strict)
MAX_PARALLEL_SYNTH = 3          # Sentences synthesized ahead of playback

# whisper-large-v3 + a Malayalam-script prompt is the only Groq STT setup that keeps
# Malayalam speech in Malayalam script (turbo hears it as Tamil; no prompt gives Manglish).
# Even so it misspells most Malayalam words (36-70 % of characters wrong on clear speech, against 0-12 % for
# Google ml-IN on the same audio), so it is only trusted for the wake word and for English.
STT_MODEL_CLOUD = "whisper-large-v3"
STT_PROMPT = "Hey Astryx. സംസാരം മലയാളത്തിലോ ഇംഗ്ലീഷിലോ ആകാം."
# Given noise, Whisper likes to repeat the end of its own prompt as if it had been said
_PROMPT_ECHO = {"ആകാം", "ഇംഗ്ലീഷിലോ ആകാം", "മലയാളത്തിലോ ഇംഗ്ലീഷിലോ ആകാം", "സംസാരം മലയാളത്തിലോ ഇംഗ്ലീഷിലോ ആകാം"}
_OTHER_INDIC_SCRIPT = re.compile(r'[ऀ-೿]')        # Devanagari … Kannada (not Malayalam)
_MALAYALAM = re.compile(r'[ഀ-ൿ]')
_REPEATED_CONJUNCT = re.compile(r'((.)്)\1{2,}')       # Whisper stutter: ന്ന്ന്ന്ന്

# Known Whisper hallucination phrases (only true subtitle repetitions)
WHISPER_HALLUCINATIONS = frozenset([
    "thank you for watching", "thanks for watching",
    "like and subscribe", "please subscribe",
    "see you next time", "thanks for listening",
    "i'll see you next time", "the end",
])

WAKE_WORD_RE = re.compile(
    r"\b(?:hey|hi|hello|ok|okay)?\s*(astryx|asterix|astrix|astrex|astryks|astriks|asteri[ck]+s|astrics|"
    r"a\s?strix|aster\s?ix|jarvis)\b[\s,.!?]*",
    re.IGNORECASE,
)
# After an explicit "hey/ok", accept the looser ways Whisper spells the name
# ("hey astrid", "hey asterisk", "hey a strikes", "hey extrix", "hey astro x").
HEY_WAKE_RE = re.compile(
    r"\b(?:hey|hi|hello|ok|okay)[\s,.!]+(astr\w*(?:\s?x)?|aster\w*|a\s?stri\w*|extri\w*|xtri\w*|ast\s?rix)\b[\s,.!?]*",
    re.IGNORECASE,
)
WAKE_WORD_ML_RE = re.compile(r"((?:[ആഅഎ]സ്[ടറ]|ആസ്ത്ര|ജാർവി|ജാര്‍?വി)[^\s,.!?]*(?:\s?എക്സ്)?)[\s,.!?]*")

DISMISSALS_EN = ("goodbye", "good bye", "thank you", "thanks", "that's all", "that is all",
                 "nevermind", "never mind", "go to sleep", "dismiss", "stop listening")
DISMISSALS_ML = ("നന്ദി", "മതി", "പോയ്ക്കോ", "ബൈ")

# Said while Astryx is talking or working: just stop
STOP_RE = re.compile(r"^\W*(?:(?:ok|okay|hey|please|no|astryx|jarvis)[\s,.!]+)*(?:stop|wait|enough|quiet|be quiet|shut up|hold on|pause|cancel|"
                     r"that'?s enough|never ?mind)\b(?:\W+\w+){0,3}\W*$|^\W*(?:\S+\s+)?(?:നിർത്ത|നിര്‍ത്ത|മതി|നിൽക്ക|മിണ്ടാതിരി)", re.IGNORECASE)


def is_echo(heard: str, spoken: list[str]) -> bool:
    """The microphone picked up Astryx's own voice: most of what was heard is what it is saying."""
    norm = lambda s: re.sub(r"[^\w\s]", "", s.lower(), flags=re.UNICODE)      # noqa: E731
    said, words = norm(" ".join(spoken)), norm(heard).split()
    if not words or not said:
        return False
    said_words = set(said.split())
    if sum(w in said_words for w in words) / len(words) >= 0.5:
        return True
    from difflib import SequenceMatcher
    text = " ".join(words)
    blocks = SequenceMatcher(None, text, said, autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size >= 4) / len(text) >= 0.6

# English partner voices for Indian-language voices: an ml-IN voice reading English sounds off, and the
# en-IN voices have a strong regional accent — English is read by a natural native-English voice.
_FEMALE_INDIC = {"ml-IN-SobhanaNeural", "hi-IN-SwaraNeural", "ta-IN-PallaviNeural", "te-IN-ShrutiNeural",
                 "kn-IN-SapnaNeural", "bn-IN-TanishaaNeural", "mr-IN-AarohiNeural", "gu-IN-DhwaniNeural"}


def _english_partner(voice: str) -> str:
    return settings.TTS_ENGLISH_VOICE_FEMALE if voice in _FEMALE_INDIC else settings.TTS_ENGLISH_VOICE


# ── Emotional delivery ──
# The LLM opens a reply (or a sentence) with a tone tag like "[warm]"; each tone shifts speaking rate,
# pitch and volume on top of the user's own voice settings. Tags are never spoken or shown.
EMOTION_PROSODY = {               # (rate %, pitch Hz, volume %)
    "neutral":    (0, 0, 0),
    "warm":       (-4, -2, 0),
    "cheerful":   (6, 6, 4),
    "excited":    (12, 10, 10),
    "playful":    (8, 8, 4),
    "confident":  (2, -3, 6),
    "calm":       (-8, -4, -6),
    "serious":    (-5, -6, 2),
    "concerned":  (-6, -3, -2),
    "empathetic": (-10, -2, -8),
    "apologetic": (-8, -5, -6),
    "curious":    (3, 5, 0),
}
EMOTION_TAG_RE = re.compile(r"\[(" + "|".join(EMOTION_PROSODY) + r")\]\s*", re.I)


def strip_emotion_tags(text: str) -> str:
    # The model sometimes drops all of a tone tag except its closing bracket, or slips into Korean for "or"
    text = re.sub(r"(?m)^[ \t]*\][ \t]*", "", EMOTION_TAG_RE.sub("", text or ""))
    return re.sub(r"\s*아니면\s*", " അല്ലെങ്കിൽ " if _MALAYALAM.search(text) else " or ", text)


def _shift(base: str, delta: int, unit: str) -> str:
    try:
        value = int(re.sub(r"[^-+0-9]", "", base) or 0) + delta
    except ValueError:
        value = delta
    return f"{value:+d}{unit}"


def is_english(text: str, lang: str) -> bool:
    """Whisper is reliable about English: Latin letters only, and it says so itself."""
    return lang == "english" and bool(re.search(r"[A-Za-z]", text)) and not re.search(r"[^\x00-\u024F\u2000-\u206F]", text)


def split_pcm(pcm: bytes, rate: int, max_s: float = 25.0) -> list[bytes]:
    """Cut long 16-bit audio at its quietest moments (the recogniser accepts under a minute per request)."""
    import numpy as np
    samples = np.frombuffer(pcm[:len(pcm) // 2 * 2], dtype="<i2")
    limit, hop, parts = int(max_s * rate), rate // 10, []
    while len(samples) > limit:
        window = samples[limit // 2:limit].astype("float32")
        frames = window[:len(window) // hop * hop].reshape(-1, hop)
        cut = limit // 2 + int((frames ** 2).mean(axis=1).argmin()) * hop + hop // 2
        parts.append(samples[:cut].tobytes())
        samples = samples[cut:]
    return parts + [samples.tobytes()]


_EMOJI = re.compile(r'[\U0001F000-\U0001FAFF☀-➿️‍]')


class _AudioPlayer:
    """One long-lived play_mp3.py --serve process: no per-sentence interpreter start-up."""

    def __init__(self) -> None:
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()

    def _ensure(self) -> subprocess.Popen:
        if self._proc and self._proc.poll() is None:
            return self._proc
        script = str(Path(__file__).parent / "play_mp3.py")
        env = {**os.environ, "PYGAME_HIDE_SUPPORT_PROMPT": "1"}
        self._proc = subprocess.Popen(
            [sys.executable, script, "--serve"],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", bufsize=1, env=env, creationflags=0x08000000,
        )
        for _ in range(10):  # skip any import banners until the worker is ready
            if self._proc.stdout.readline().strip() == "ready":
                break
        return self._proc

    def warm(self) -> None:
        with self._lock:
            try:
                self._ensure()
            except Exception as e:
                logger.warning("audio_player_warm_failed", error=str(e))

    def play(self, path: str) -> bool:
        """Blocking: plays the file (the worker deletes it). Returns True on success."""
        with self._lock:
            try:
                proc = self._ensure()
                proc.stdin.write(path + "\n")
                proc.stdin.flush()
                return proc.stdout.readline().strip() == "done"
            except Exception as e:
                logger.error("audio_player_error", error=str(e))
                self._proc = None
                return False

    def interrupt(self) -> None:
        """Stop the current sentence immediately (the worker restarts lazily)."""
        proc = self._proc
        self._proc = None
        if proc and proc.poll() is None:
            try:
                proc.kill()
            except Exception:
                pass


_player = _AudioPlayer()


class VoiceEngine:
    def __init__(self):
        self.is_listening = False
        self.main_loop = None
        self.whisper_model = None
        self.selected_voice: str = "ml-IN-MidhunNeural"  # Default to native Malayalam neural voice
        self.selected_rate: str = "+0%"                   # TTS rate adjustment
        self.selected_pitch: str = "+0Hz"                 # TTS pitch adjustment
        self.emotion: str = "neutral"                     # current delivery tone (see EMOTION_PROSODY)
        self.mood_hint: str = "neutral"                   # tone suited to the user's mood (set per message)
        self._tagged_reply = False                        # the LLM is supplying [tone] tags this reply
        self._available_voices: list[dict] | None = None  # Cached voice list

        # ── Rolling Ambient Transcript Buffer ──
        self.rolling_transcripts: list[dict] = []  # [{role: 'speaker', text: '...'}]
        self.max_rolling_history: int = 10

        # ── State machine ──
        self._is_speaking = False        # True during entire TTS pipeline
        # Silent mode: show replies without speaking them (meetings, late nights). Toggle from the UI / palette.
        from config import settings as _settings
        self.silent = not _settings.VOICE_OUTPUT_ENABLED
        self._in_conversation = False    # True during conversation mode
        self._interrupted = False        # The user spoke over us: drop the rest of this reply
        self._saying: list[str] = []     # Latest sentences spoken, to recognise our own echo
        self._barge_busy = False
        self._wake_busy = False          # A wake-word transcription is in flight
        self._short_clips: dict[tuple, bytes] = {}      # spoken audio of short phrases
        self._owner_at = self._refused_at = -1e9        # time.monotonic() of the last time each happened
        self._call_audio: tuple[float, bytes, int] | None = None     # "Hey Astryx" just heard: helps to recognise a short command
        self._name_spotter = None        # core/wake_word.py; False = not available, every segment goes to the cloud
        self._commands_in_flight = 0     # Voice commands being transcribed
        self._speak_lock = asyncio.Lock() # Lock to prevent concurrent voice overlap
        self._synth_sem = asyncio.Semaphore(MAX_PARALLEL_SYNTH)
        self._voice_down_until: dict[str, float] = {}   # voice → skip it until (time.monotonic())

        # ── VAD (Voice Activity Detection) ──
        self.vad_sensitivity: int = VAD_SENSITIVITY_DEFAULT  # 1-10, default 3
        self._update_vad_threshold()

        # ── Cooldown timestamps ──
        self._speech_ended_at = 0.0      # time.monotonic() when last TTS finished
        self._last_activation_at = 0.0   # time.monotonic() when last activated

        # Load persisted voice from settings
        if settings.TTS_VOICE and settings.TTS_VOICE != "af_heart":
            self.selected_voice = settings.TTS_VOICE

    @property
    def prefers_malayalam(self) -> bool:
        return self.selected_voice.startswith("ml-IN")

    def add_to_rolling_transcript(self, speaker: str, text: str):
        """Buffer ambient room conversation for contextual chime-ins."""
        self.rolling_transcripts.append({"speaker": speaker, "text": text})
        if len(self.rolling_transcripts) > self.max_rolling_history:
            self.rolling_transcripts.pop(0)

    def get_rolling_context_prompt(self) -> str:
        """Format ambient rolling context for LLM prompt."""
        if not self.rolling_transcripts:
            return ""
        lines = [f"{t['speaker']}: {t['text']}" for t in self.rolling_transcripts]
        return "Recent Ambient Conversation:\n" + "\n".join(lines)

    # ─── Guard: should we process ANY audio right now? ────────────
    def _audio_blocked(self) -> bool:
        """Return True if we should reject all incoming audio (our own voice / its echo)."""
        if self._is_speaking:
            return True
        return time.monotonic() - self._speech_ended_at < COOLDOWN_SECONDS

    # ─── Guard: can we activate right now? ────────────────────────
    def _can_activate(self) -> bool:
        """Prevent rapid re-activation loops."""
        return time.monotonic() - self._last_activation_at > ACTIVATION_COOLDOWN

    # ─── Pre-load heavy models on startup ───────────────────────
    async def preload(self, force_whisper: bool = False):
        """Warm the audio player; load the local fallback STT model only when it will be used.

        With Groq configured the local model is just a fallback, so it is loaded lazily on the
        first cloud failure instead of costing ~200 MB of RAM (and CPU) on every start-up.
        """
        await asyncio.to_thread(_player.warm)
        if settings.GROQ_API_KEY.strip() and not force_whisper:
            return
        try:
            import psutil
            free_gb = psutil.virtual_memory().available / 2**30
            if free_gb < 1.2:
                # Loading another model into an already-swapping machine freezes everything
                logger.warning("skipping_local_whisper_low_memory", free_gb=round(free_gb, 2))
                return
        except Exception:
            pass
        if not self.whisper_model:
            logger.info("preloading_whisper_model")

            def _load():
                from faster_whisper import WhisperModel
                self.whisper_model = WhisperModel(settings.STT_MODEL, device="auto", compute_type="int8")

            await asyncio.to_thread(_load)
            logger.info("whisper_model_ready")

    # ─── Wake trigger ───────────────────────────────────────────
    async def trigger_wake(self):
        """Trigger the Electron window to open/focus."""
        logger.info("wake_word_detected", word="ASTRYX")
        await ws_manager.broadcast_typed("wake_up", {})

    # ─── Handle clap event from browser ─────────────────────────
    async def handle_clap(self):
        """Called when the browser detects a clap. Activate ASTRYX."""
        if self._in_conversation or self._audio_blocked() or not self._can_activate():
            logger.debug("clap_rejected_blocked")
            return
        logger.info("clap_detected_from_browser")
        await self._activate()

    def _pcm_to_wav_bytes(self, raw_pcm: bytes, sample_rate: int) -> bytes:
        buf = io.BytesIO()
        with wave.open(buf, 'wb') as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(raw_pcm)
        return buf.getvalue()

    def _save_to_wav(self, raw_pcm: bytes, sample_rate: int) -> str:
        tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".wav")
        tmp.close()
        with open(tmp.name, "wb") as f:
            f.write(self._pcm_to_wav_bytes(raw_pcm, sample_rate))
        return tmp.name

    def _compute_audio_energy(self, raw_pcm: bytes) -> float:
        """Compute RMS energy of int16 PCM audio."""
        if len(raw_pcm) < 4:
            return 0.0
        n_samples = len(raw_pcm) // 2
        try:
            samples = struct.unpack(f'<{n_samples}h', raw_pcm[:n_samples * 2])
        except struct.error:
            return 0.0
        if not samples:
            return 0.0
        sum_sq = sum(s * s for s in samples)
        return (sum_sq / n_samples) ** 0.5

    def _is_hallucination(self, text: str) -> bool:
        """Check if Whisper output is a known hallucination, the echoed prompt, or empty punctuation."""
        cleaned = text.strip().lower().rstrip('.!?,')
        if not cleaned or cleaned in WHISPER_HALLUCINATIONS or cleaned in ("", ".", "..", "...", "you"):
            return True
        return "സംസാരം മലയാളത്തിലോ" in cleaned  # Whisper repeating its prompt on noise

    def _split_wake_word(self, text: str) -> tuple[bool, str]:
        """Return (wake word present, the rest of the utterance after it)."""
        for rx in (WAKE_WORD_RE, HEY_WAKE_RE, WAKE_WORD_ML_RE):
            m = rx.search(text)
            if m:
                return True, text[m.end():].strip(" ,.!?")
        return False, ""

    def _name_in(self, raw_pcm: bytes, sample_rate: int) -> bool | None:
        """Is "Astryx" in this segment? Decided on this computer; None when the spotter can't run."""
        if self._name_spotter is None:
            try:
                from core.wake_word import LOOSE, WakeWord
                self._name_spotter = WakeWord(LOOSE)      # the transcript has the last word, so be generous here
            except Exception as e:
                logger.warning("name_spotter_unavailable", error=str(e)[:160])
                self._name_spotter = False
        return self._name_spotter.in_clip(raw_pcm, sample_rate, anywhere=True) if self._name_spotter else None

    async def _from_owner(self, raw_pcm: bytes, sample_rate: int) -> str:
        """"owner" may give commands; "stranger", "unclear" and "short" may not. Always "owner" until Voice ID is taught, or when it's switched off."""
        from core.voice_id import voice_id
        if not (voice_id.enrolled and owner.only_me):
            return "owner"
        verdict = await voice_id.check(raw_pcm, sample_rate)
        call, self._call_audio = self._call_audio, None
        if verdict in ("unclear", "short") and call and call[2] == sample_rate and time.monotonic() - call[0] < 30:
            verdict = await voice_id.check(call[1] + raw_pcm, sample_rate)
        if verdict == "owner":
            self._owner_at = time.monotonic()
        elif verdict == "short" and time.monotonic() - self._owner_at < OWNER_RECENT_S:
            return "owner"
        return verdict

    async def _refuse(self, verdict: str, text: str) -> None:
        logger.info("voice_refused", verdict=verdict)
        if verdict == "stranger":
            if time.monotonic() - self._refused_at < REFUSE_EVERY_S:
                return
            self._refused_at = time.monotonic()
        who = "my owner" if owner.call == "sir" else owner.call
        if _MALAYALAM.search(text):
            line = (f"നിങ്ങൾ എന്റെ യജമാനനല്ല. {'എന്റെ ഉടമ' if owner.call == 'sir' else who} പറഞ്ഞാൽ മാത്രമേ ഞാൻ അനുസരിക്കൂ." if verdict == "stranger"
                    else "ശബ്ദം വ്യക്തമായില്ല. ഒരു മുഴുവൻ വാചകമായി ഒന്നുകൂടി പറയാമോ?")
        else:
            line = (f"You are not my master. You can't command me. I only listen to {who}." if verdict == "stranger"
                    else f"I can't tell if that's {who}. Please say it again as a full sentence.")
        await self.speak(line)

    # ─── Handle audio from browser in wake-word mode ────────────
    async def handle_audio_chunk(self, audio_b64: str, sample_rate: int = 16000):
        """A speech segment captured while idle: look for the wake word (and an inline command)."""
        if self._audio_blocked() or self._wake_busy:
            return

        self._wake_busy = True
        try:
            raw_audio = base64.b64decode(audio_b64)
            energy = self._compute_audio_energy(raw_audio)
            if energy < self.vad_threshold:
                logger.debug("audio_chunk_too_quiet", energy=f"{energy:.1f}", threshold=self.vad_threshold)
                return
            from core.presentation_controller import presentation_controller
            called = False
            if not (presentation_controller.voice_control_enabled or presentation_controller.is_slideshow_active()):
                called = await asyncio.to_thread(self._name_in, raw_audio, sample_rate)
                if called is False:
                    return          # not for us: the room's conversation never leaves this computer
            seconds = len(raw_audio) / 2 / sample_rate
            if called and seconds < NAME_ONLY_S and self._can_activate():
                logger.info("name_heard_locally", seconds=round(seconds, 2))
                self._call_audio = (time.monotonic(), raw_audio, sample_rate)
                await self._activate()      # just the name: no need to wait for the cloud
                return
            text = await self._transcribe_pcm(raw_audio, sample_rate, malayalam=False)
        except Exception as e:
            logger.error("handle_audio_chunk_error", error=str(e))
            return
        finally:
            self._wake_busy = False

        if not text or self._is_hallucination(text):
            return
        logger.info("browser_audio_heard", text=text, energy=f"{energy:.1f}")

        # Presentation slide commands (work during slideshow without full wake word)
        from core.presentation_controller import presentation_controller
        if presentation_controller.voice_control_enabled or presentation_controller.is_slideshow_active():
            if await self._from_owner(raw_audio, sample_rate) == "stranger":
                return          # no speech here: it would interrupt the talk
            handled, slide_msg = presentation_controller.try_handle_command(text)
            if handled:
                logger.info("presentation_voice_command", text=text, result=slide_msg)
                await ws_manager.broadcast_typed("voice_transcription", {"text": text})
                if not self._in_conversation:
                    self._in_conversation = True
                    await ws_manager.broadcast_typed("conversation_started", {})
                await self.speak(slide_msg)
                return

        woke, rest = self._split_wake_word(text)
        if not woke:
            return
        if not self._can_activate():
            logger.debug("activation_cooldown_active")
            return

        # Addressed to us: a Malayalam command in the same breath is worth hearing properly
        if rest and settings.STT_GOOGLE_MALAYALAM and _MALAYALAM.search(rest):
            better = await self._google_malayalam(raw_audio, sample_rate) or ""
            woke_again, better_rest = self._split_wake_word(better)
            if woke_again:
                rest = better_rest

        if len(rest.split()) >= 2 or (_MALAYALAM.search(rest) and len(rest) >= 6):
            verdict = await self._from_owner(raw_audio, sample_rate)
            if verdict != "owner":
                self._last_activation_at = time.monotonic()
                await self._refuse(verdict, rest)
                return
            # "Astryx, what's the weather" — skip the greeting and answer straight away
            await self._activate(silent=True)
            await ws_manager.broadcast_typed("voice_transcription", {"text": rest})
            from core.orchestrator import orchestrator
            await orchestrator.handle_message(rest, spoken=True)
        else:
            self._call_audio = (time.monotonic(), raw_audio, sample_rate)
            await self._activate()

    # ─── Handle voice command from browser ──────────────────────
    async def handle_voice_command(self, audio_b64: str, sample_rate: int = 16000):
        """Called when browser sends a complete utterance during conversation mode."""
        from core.voice_id import voice_id
        if voice_id.enrolling:
            await self._teach_voice(audio_b64, sample_rate)
            return
        if not self._in_conversation:
            # The renderer still thinks we're in conversation; treat it as a wake-mode segment
            await self.handle_audio_chunk(audio_b64, sample_rate)
            return
        if self._audio_blocked():
            return

        self._commands_in_flight += 1
        try:
            raw_audio = base64.b64decode(audio_b64)
            energy = self._compute_audio_energy(raw_audio)
            if energy < min(float(self.vad_threshold), 0.5):
                logger.debug("voice_command_too_quiet", energy=f"{energy:.1f}", threshold=self.vad_threshold)
                return
            command_text = await self._transcribe_pcm(raw_audio, sample_rate)
        except Exception as e:
            logger.error("handle_voice_command_error", error=str(e))
            return
        finally:
            self._commands_in_flight -= 1

        if not command_text or len(command_text.strip()) < 2 or self._is_hallucination(command_text):
            return
        if self._audio_blocked():
            return  # we started speaking meanwhile (e.g. a previous command answered)

        await self._run_command(command_text, raw_audio, sample_rate)

    async def _teach_voice(self, audio_b64: str, sample_rate: int) -> None:
        from core.voice_id import voice_id
        if self._audio_blocked():
            return
        note = await voice_id.add_sample(base64.b64decode(audio_b64), sample_rate)
        await ws_manager.broadcast_typed("voice_id_status", voice_id.status(note))
        if not voice_id.enrolling:
            self._in_conversation = False
            await ws_manager.broadcast_typed("conversation_ended", {})
            await self.speak(note)

    # ─── Talking over Astryx ────────────────────────────────────
    async def interrupt_speech(self) -> None:
        self._interrupted = True
        await asyncio.to_thread(_player.interrupt)
        for _ in range(30):
            if not self._is_speaking:
                return
            await asyncio.sleep(0.1)

    async def handle_barge_in(self, audio_b64: str, sample_rate: int = 16000):
        """Speech picked up while Astryx was talking or working. Its own echo is ignored; "stop" stops it;
        anything else said during a conversation interrupts and is answered."""
        if self._barge_busy:
            return
        self._barge_busy = True
        try:
            raw_audio = base64.b64decode(audio_b64)
            speaking = self._is_speaking
            # Outside a conversation nobody has addressed us yet, so the audio stays away from Google
            text = await self._transcribe_pcm(raw_audio, sample_rate, malayalam=self._in_conversation)
        except Exception as e:
            logger.error("barge_in_error", error=str(e))
            return
        finally:
            self._barge_busy = False
        if not text or self._is_hallucination(text) or is_echo(text, self._saying if speaking else []):
            return
        from core.orchestrator import orchestrator
        if STOP_RE.search(text):
            logger.info("barge_in_stop", text=text)
            await orchestrator.cancel_execution()
            await self.interrupt_speech()
            await ws_manager.broadcast_typed("status", {"orb_state": "listening" if self._in_conversation else "standby"})
            return
        woke, rest = self._split_wake_word(text)
        command = rest if woke else text
        # While it is still working, only "stop" counts: background talk must not cancel the task
        if not speaking or not (self._in_conversation or woke) or len(command.split()) < 2:
            return
        if await self._from_owner(raw_audio, sample_rate) == "stranger":
            return      # someone else talking doesn't cut the answer short
        logger.info("barge_in", text=command)
        await self.interrupt_speech()
        self._in_conversation = True
        await self._run_command(command, raw_audio, sample_rate)

    async def _run_command(self, command_text: str, raw_audio: bytes, sample_rate: int) -> None:
        logger.info("command_recognized", text=command_text)

        # A spoken "yes" to something risky must be in the owner's voice (once it has been taught)
        from core.approvals import approvals, NO_RE, YES_RE
        from core.mail_client import mail_client
        from core.voice_id import voice_id
        is_owner = True
        if voice_id.enrolled and (approvals.pending or mail_client.pending_draft):
            is_owner = await voice_id.matches(raw_audio, sample_rate)
            if not is_owner and approvals.pending and YES_RE.search(command_text):
                await ws_manager.broadcast_typed("voice_transcription", {"text": command_text})
                await self.speak("I couldn't confirm that was your voice. Say a full sentence, like: yes Astryx, go ahead and do it. "
                                 "Or use the button on screen.")
                return

        # Nobody else gives orders. Anyone may still turn down a risky action.
        if not (approvals.pending and NO_RE.search(command_text) and len(command_text.split()) <= 4):
            verdict = await self._from_owner(raw_audio, sample_rate)
            if verdict != "owner":
                await ws_manager.broadcast_typed("voice_transcription", {"text": command_text})
                await self._refuse(verdict, command_text)
                return

        # Presentation slide navigation (next / previous / end)
        from core.presentation_controller import presentation_controller
        handled, slide_msg = presentation_controller.try_handle_command(command_text)
        if handled:
            await ws_manager.broadcast_typed("voice_transcription", {"text": command_text})
            await self.speak(slide_msg)
            return

        # Dismissal — only short utterances, so "thanks, now open Chrome" still runs
        plain = command_text.lower().strip(" .!?,")
        if len(plain.split()) <= 4 and any(d in plain for d in DISMISSALS_EN + DISMISSALS_ML):
            self._in_conversation = False
            await self.speak("ശരി, ആവശ്യമുള്ളപ്പോൾ വിളിക്കൂ." if self.prefers_malayalam
                             else f"Of course, {owner.call}. I'll be here if you need me.")
            await ws_manager.broadcast_typed("conversation_ended", {})
            self._consolidate_memory()
            await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
            logger.info("conversation_dismissed")
            return

        # A leading wake word inside a conversation is just noise to the LLM
        woke, rest = self._split_wake_word(command_text)
        if woke and rest:
            command_text = rest

        await ws_manager.broadcast_typed("voice_transcription", {"text": command_text})
        from core.orchestrator import orchestrator
        await orchestrator.handle_message(command_text, spoken=True, can_approve=is_owner)

    # ─── Handle conversation silence from browser ───────────────
    async def handle_silence_timeout(self):
        """Called when browser reports sustained silence during conversation."""
        if not self._in_conversation:
            return
        from core.orchestrator import orchestrator
        busy = orchestrator.current_task is not None and not orchestrator.current_task.done()
        if self._is_speaking or self._commands_in_flight or busy:
            logger.debug("silence_timeout_ignored_busy")
            return
        self._in_conversation = False
        await ws_manager.broadcast_typed("conversation_ended", {})
        self._consolidate_memory()
        await self.speak("ശരി, ഞാൻ ഇവിടെയുണ്ട്." if self.prefers_malayalam else f"Standing by, {owner.call}.")
        await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
        logger.info("conversation_mode_ended")

    # ─── Activate ASTRYX ────────────────────────────────────────
    async def _activate(self, silent: bool = False):
        """Activate ASTRYX — open UI, greet, enter conversation mode."""
        if self._is_speaking:
            return

        self._last_activation_at = time.monotonic()
        sound_effects.play("wake")
        logger.info("jarvis_activating")

        # Set conversation mode BEFORE speaking so post-speech state is correct
        self._in_conversation = True
        await self.trigger_wake()

        if not silent:
            from core.personal_curator import personal_curator
            greeting = personal_curator.activation_greeting(self.prefers_malayalam)
            await self.speak(greeting or ("പറയൂ, ഞാൻ കേൾക്കുന്നുണ്ട്." if self.prefers_malayalam else f"Yes, {owner.call}?"),
                             emotion="warm")
        else:
            await ws_manager.broadcast_typed("conversation_started", {})
            await ws_manager.broadcast_typed("status", {"orb_state": "listening"})

        logger.info("conversation_mode_started")

    @staticmethod
    def _consolidate_memory() -> None:
        try:
            from core.long_term_memory import long_term_memory
            long_term_memory.flush()
        except Exception:
            pass

    async def summon(self):
        """Dedicated summon hotkey: greet and start listening, or end the current conversation."""
        if self._in_conversation:
            await self.toggle_manual_voice()
        elif not self._is_speaking:
            await self._activate()

    async def toggle_manual_voice(self):
        """Manually toggle voice listening mode from the UI button."""
        if self._in_conversation:
            self._in_conversation = False
            await ws_manager.broadcast_typed("conversation_ended", {})
            self._consolidate_memory()
            await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
            logger.info("manual_voice_stopped")
        else:
            await self._activate(silent=True)
            logger.info("manual_voice_started")

    # ─── Speech-to-text ─────────────────────────────────────────
    async def _groq_transcribe(self, wav_bytes: bytes, language: str | None = None) -> tuple[str, str]:
        import aiohttp
        data = aiohttp.FormData()
        data.add_field("file", wav_bytes, filename="audio.wav", content_type="audio/wav")
        data.add_field("model", STT_MODEL_CLOUD)
        data.add_field("response_format", "verbose_json")
        data.add_field("temperature", "0")
        data.add_field("prompt", STT_PROMPT)
        if language:
            data.add_field("language", language)
        headers = {"Authorization": f"Bearer {settings.GROQ_API_KEY}"}
        timeout = aiohttp.ClientTimeout(total=10.0, connect=3.0)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post("https://api.groq.com/openai/v1/audio/transcriptions",
                                    data=data, headers=headers) as resp:
                if resp.status != 200:
                    logger.warning("groq_whisper_failed", status=resp.status, body=(await resp.text())[:120])
                    return "", ""
                j = await resp.json()
                segs = j.get("segments") or []
                if segs:
                    # Whisper turns room noise into confident-looking gibberish; its own
                    # per-segment no-speech probability tells us when nobody was talking.
                    no_speech = sum(s.get("no_speech_prob", 0.0) for s in segs) / len(segs)
                    logprob = sum(s.get("avg_logprob", 0.0) for s in segs) / len(segs)
                    if no_speech > 0.6 or logprob < -1.2:   # "noise": heard, but nobody talking
                        logger.info("stt_rejected_as_noise", no_speech=round(no_speech, 2),
                                    logprob=round(logprob, 2), text=(j.get("text") or "")[:40])
                        return "", "noise"
                return (j.get("text") or "").strip(), (j.get("language") or "").lower()

    async def _google_malayalam(self, raw_pcm: bytes, sample_rate: int) -> str | None:
        """Malayalam speech → text with Google's recogniser ('' when it hears no words, None when it can't be reached)."""
        def _recognize(pcm: bytes) -> str | None:
            import speech_recognition as sr
            rec = sr.Recognizer()
            rec.operation_timeout = 8
            try:
                return rec.recognize_google(sr.AudioData(pcm, sample_rate, 2), language="ml-IN")
            except sr.UnknownValueError:
                return ""
            except Exception as e:
                logger.warning("google_stt_failed", error=str(e)[:120])
                return None

        parts = await asyncio.gather(*(asyncio.to_thread(_recognize, p) for p in split_pcm(raw_pcm, sample_rate)))
        return " ".join(p for p in parts if p).strip() or (None if None in parts else "")

    async def _transcribe_pcm(self, raw_pcm: bytes, sample_rate: int, apply_learning: bool = True,
                              malayalam: bool = True) -> str:
        """STT on raw 16-bit PCM.

        Groq whisper decides whether it was English; Malayalam is taken from Google ml-IN, started at the same
        time when the Malayalam voice is selected. Local faster-whisper is the offline fallback.
        malayalam=False (wake-word listening) never sends audio to Google.
        """
        wav_bytes = self._pcm_to_wav_bytes(raw_pcm, sample_rate)
        raw_text, lang = "", ""
        use_google = malayalam and settings.STT_GOOGLE_MALAYALAM
        google = (asyncio.create_task(self._google_malayalam(raw_pcm, sample_rate))
                  if use_google and self.prefers_malayalam else None)

        if settings.GROQ_API_KEY and settings.GROQ_API_KEY.strip():
            try:
                raw_text, lang = await self._groq_transcribe(wav_bytes)
                # Malayalam speech occasionally comes back in another Indic script (Tamil,
                # Gurmukhi…) — re-run it pinned to Malayalam.
                wrong_script = _OTHER_INDIC_SCRIPT.search(raw_text) and not _MALAYALAM.search(raw_text)
                if wrong_script and not use_google and (lang == "malayalam" or self.prefers_malayalam):
                    retry, _ = await self._groq_transcribe(wav_bytes, language="ml")
                    if retry:
                        raw_text = retry
                if raw_text:
                    logger.info("groq_whisper_transcription_success", text=raw_text[:60], lang=lang)
            except Exception as groq_err:
                logger.warning("groq_whisper_exception", error=str(groq_err))

        if use_google and not is_english(raw_text, lang):
            if google is None and (lang in ("malayalam", "sinhala") or _MALAYALAM.search(raw_text)):
                google = asyncio.create_task(self._google_malayalam(raw_pcm, sample_rate))
            heard = await google if google else ""
            if heard:
                logger.info("google_malayalam_success", text=heard[:60], whisper=raw_text[:60])
                raw_text = heard
            elif heard is not None and _MALAYALAM.search(raw_text):
                # Google heard no words; Whisper alone writes nonsense Malayalam for noise and mumbling
                logger.info("malayalam_unconfirmed", whisper=raw_text[:60])
                return ""
        if (lang == "noise" and not raw_text) or raw_text.strip(" .,!?") in _PROMPT_ECHO:
            return ""

        if not raw_text:
            if not self.whisper_model:
                try:
                    await self.preload(force_whisper=True)
                except Exception as e:
                    logger.error("whisper_model_load_failed", error=str(e))
            if not self.whisper_model:
                logger.warning("whisper_model_not_ready")
                return ""
            wav_path = self._save_to_wav(raw_pcm, sample_rate)

            def _run():
                segments, _ = self.whisper_model.transcribe(
                    wav_path, beam_size=5, vad_filter=True, initial_prompt=STT_PROMPT,
                )
                return " ".join(seg.text for seg in segments).strip()

            try:
                raw_text = await asyncio.to_thread(_run)
            except Exception as local_err:
                logger.error("local_whisper_failed", error=str(local_err))
            finally:
                try:
                    os.remove(wav_path)
                except Exception:
                    pass

        raw_text = _REPEATED_CONJUNCT.sub(r"\1\1", raw_text).strip()

        if apply_learning and raw_text:
            from core.voice_learning import voice_learning
            corrected = voice_learning.post_process_transcription(raw_text)
            if corrected != raw_text:
                logger.info("voice_learning_applied", original=raw_text, corrected=corrected)
            return corrected
        return raw_text

    async def _transcribe_file(self, filepath: str, apply_learning: bool = True) -> str:
        """Transcribe a WAV file (kept for callers that work with files)."""
        try:
            with wave.open(filepath, "rb") as wf:
                rate = wf.getframerate()
                pcm = wf.readframes(wf.getnframes())
        except Exception as e:
            logger.error("transcribe_file_read_failed", error=str(e))
            return ""
        return await self._transcribe_pcm(pcm, rate, apply_learning)

    # ─── Text to Speech ─────────────────────────────────────────
    def sanitize_text_for_tts(self, text: str) -> str:
        """Strip everything that should not be spoken: reasoning, code, tool tags, markdown,
        URLs, emojis and literal symbols, while keeping natural pauses."""
        if not text:
            return ""
        tone_tags = EMOTION_TAG_RE.findall(text)
        text = strip_emotion_tags(text)

        # Remove thinking blocks (<think>...</think>) completely, including unclosed <think> during streaming
        text = re.sub(r'<think>[\s\S]*?(?:</think>|$)', ' ', text, flags=re.IGNORECASE)
        text = re.sub(r'(?:Thinking Process|Thought):[\s\S]*?\n\n', ' ', text, flags=re.IGNORECASE)

        # Remove markdown code blocks completely
        text = re.sub(r'```[\s\S]*?```', ' ', text)

        # Remove XML tool tags and contents (including unclosed tags during streaming)
        text = re.sub(r'<[A-Z_]+>[\s\S]*?(?:</[A-Z_]+>|$)', ' ', text)
        text = re.sub(r'<[^>]+>', ' ', text)

        # Remove system observation and result brackets (and an echoed "System Result:" lead-in)
        text = re.sub(r'\[System (?:Result|Error):[\s\S]*?\]', ' ', text)
        text = re.sub(r'\b(?:System (?:Result|Error)|Observation|Saved file)\s*:\s*', ' ', text, flags=re.IGNORECASE)
        # File paths are unreadable when spoken ("C: MyProject Jarvis backend data …")
        text = re.sub(r'[A-Za-z]:[\\/][^\s,;)]*', ' ', text)

        text = re.sub(r'https?://\S+', ' ', text)
        text = re.sub(r'^#+\s+', '', text, flags=re.MULTILINE)
        text = re.sub(r'[-=]{3,}', ' ', text)
        text = _EMOJI.sub('', text)

        text = text.replace('*', '').replace('_', '').replace('`', '').replace('#', '').replace('~', '')
        text = text.replace('\\', ' ').replace('/', ' ').replace('|', ' ').replace('=', ' ').replace('+', ' ')
        text = text.replace('[', ' ').replace(']', ' ').replace('(', ' ').replace(')', ' ')
        text = text.replace('{', ' ').replace('}', ' ').replace('<', ' ').replace('>', ' ')

        text = re.sub(r'\.{2,}', ', ', text)
        text = re.sub(r'\s+', ' ', text).strip()
        # Keep the tone tag (brackets were stripped above) so speak_stream can apply and remove it
        return f"[{tone_tags[-1].lower()}] {text}" if tone_tags and text else text

    def _voice_for(self, sentence: str) -> str:
        """Pick a voice that natively speaks the sentence's language."""
        prefix = self.selected_voice[:5]
        if _MALAYALAM.search(sentence):
            return self.selected_voice if prefix == "ml-IN" else "ml-IN-MidhunNeural"
        if re.search(r'[ऀ-ॿ]', sentence):
            return self.selected_voice if prefix == "hi-IN" else "hi-IN-SwaraNeural"
        if re.search(r'[஀-௿]', sentence):
            return self.selected_voice if prefix == "ta-IN" else "ta-IN-PallaviNeural"
        if prefix in ("ml-IN", "hi-IN", "ta-IN", "te-IN", "kn-IN", "bn-IN", "mr-IN", "gu-IN", "en-IN"):
            return _english_partner(self.selected_voice)
        return self.selected_voice

    def _infer_emotion(self, sentence: str) -> str:
        """Tone from what the sentence says, falling back to the mood of the conversation."""
        s = sentence.lower()
        if re.search(r"\b(sorry|apologi[sz]e|unfortunately|i couldn'?t|i can'?t|failed)\b", s):
            return "apologetic"
        if re.search(r"\b(warning|careful|danger|urgent|critical|risk|immediately)\b", s):
            return "concerned"
        if re.search(r"\b(congratulations|congrats|amazing|fantastic|incredible|awesome|brilliant|well done)\b", s):
            return "excited"
        if self.mood_hint in ("empathetic", "calm"):
            return self.mood_hint          # stay gentle with a stressed user, whatever the sentence
        if sentence.rstrip().endswith("!"):
            return "cheerful"
        if sentence.rstrip().endswith("?"):
            return "curious"
        return self.mood_hint

    async def _take_emotion(self, sentence: str) -> str:
        """Pick the sentence's tone: an explicit [tag] from the LLM wins, otherwise it is inferred.
        Strips the tag and tells the UI when the tone changes."""
        tags = EMOTION_TAG_RE.findall(sentence)
        clean = strip_emotion_tags(sentence) if tags else sentence
        if tags:
            emotion = tags[-1].lower()
            self._tagged_reply = True
        elif self._tagged_reply:
            emotion = self.emotion          # the model is steering the tone; keep its last choice
        else:
            emotion = self._infer_emotion(clean)
        if emotion != self.emotion:
            self.emotion = emotion
            await ws_manager.broadcast_typed("emotion", {"emotion": emotion})
        return clean

    async def _synthesize(self, text: str, voice: str, emotion: str = "neutral") -> str | None:
        """edge-tts → temp mp3 path (None on failure). Runs ahead of playback."""
        import edge_tts
        d_rate, d_pitch, d_vol = EMOTION_PROSODY.get(emotion, (0, 0, 0))
        rate = _shift(self.selected_rate, d_rate, "%")
        pitch = _shift(self.selected_pitch, d_pitch, "Hz")
        volume = f"{d_vol:+d}%"

        def _saved(audio: bytes) -> str:
            fd, path = tempfile.mkstemp(suffix=".mp3")
            with os.fdopen(fd, "wb") as f:
                f.write(audio)
            return path
        key = (text, voice, rate, pitch, volume)
        if key in self._short_clips:            # "Yes, sir?" again: no trip to the internet
            return _saved(self._short_clips[key])
        async with self._synth_sem:
            # Microsoft's "Multilingual" voices intermittently return no audio for hours while the plain voice of
            # the same speaker works; a voice that just failed is skipped for a while instead of stalling every sentence
            sibling = voice.replace("Multilingual", "")
            order = [sibling, voice, sibling] if time.monotonic() < self._voice_down_until.get(voice, 0) \
                else [voice, sibling, voice]
            for attempt, use in enumerate(order):
                try:
                    audio = bytearray()

                    async def _collect():
                        async for chunk in edge_tts.Communicate(
                            text, use, rate=rate, pitch=pitch, volume=volume
                        ).stream():
                            if chunk["type"] == "audio":
                                audio.extend(chunk["data"])

                    await asyncio.wait_for(_collect(), timeout=8)
                    if audio:
                        if len(text) <= 40 and len(self._short_clips) < 30:
                            self._short_clips[key] = bytes(audio)
                        return _saved(audio)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.warning("edge_tts_failed", attempt=attempt + 1, voice=use, error=str(e))
                    if use == voice != sibling:
                        self._voice_down_until[voice] = time.monotonic() + 600
                    await asyncio.sleep(0.3 * (attempt + 1))
        return None

    def _play_sapi(self, sentence: str) -> bool:
        """Last-resort offline voice (English only — SAPI cannot pronounce Malayalam)."""
        try:
            import pythoncom
            import win32com.client
            pythoncom.CoInitialize()
            spk = win32com.client.Dispatch("SAPI.SpVoice")
            voices = spk.GetVoices()
            for i in range(voices.Count):
                v_name = voices.Item(i).GetDescription().lower()
                if "hazel" in v_name or "great britain" in v_name or "zira" in v_name:
                    spk.Voice = voices.Item(i)
                    break
            spk.Rate = 1
            spk.Speak(sentence)
            pythoncom.CoUninitialize()
            return True
        except Exception as e:
            logger.error("sapi_playback_error", error=str(e))
            return False

    def _prepare_sentence(self, sentence: str) -> str:
        text = self.sanitize_text_for_tts(sentence)
        if not text or not re.search(r'[a-zA-Z0-9ഀ-ൿऀ-ॿ஀-௿]', text):
            return ""
        from core.pronunciation import pronunciation_manager
        return pronunciation_manager.apply_plain(text)

    async def speak_stream(self, sentence_queue: asyncio.Queue, language: str = "en",
                           emotion: str = "neutral") -> None:
        """Consume sentences from the queue and speak them in order.

        Synthesis is pipelined: every sentence starts synthesizing the moment it arrives,
        so sentence N+1 is ready by the time sentence N finishes playing.
        This method is the SOLE controller of the speaking state (mic is muted throughout).
        """
        from core.context import source
        if self.silent or source.get() == "phone":     # asked from the phone: the answer goes there
            # Silent mode: replies are shown, not spoken. Drain the queue so the producer never blocks.
            while await sentence_queue.get() is not None:
                pass
            await ws_manager.broadcast_typed("tts_playback_complete", {})
            await ws_manager.broadcast_typed("status", {"orb_state": "listening" if self._in_conversation else "standby"})
            return
        async with self._speak_lock:
            self._is_speaking = True
            self._interrupted = False
            self._saying = []
            self.emotion = emotion if emotion in EMOTION_PROSODY else "neutral"
            self._tagged_reply = False
            await ws_manager.broadcast_typed("emotion", {"emotion": self.emotion})
            await ws_manager.broadcast_typed("tts_start", {})
            await ws_manager.broadcast_typed("status", {"orb_state": "speaking"})

            pending: asyncio.Queue = asyncio.Queue()

            async def produce():
                try:
                    while True:
                        sentence = await sentence_queue.get()
                        if sentence is None:
                            break
                        if self._interrupted:
                            continue
                        text = self._prepare_sentence(await self._take_emotion(sentence))
                        if not text:
                            continue
                        voice = self._voice_for(text)
                        logger.info("tts_generating", text=text[:80], voice=voice, emotion=self.emotion)
                        await pending.put((text, asyncio.create_task(self._synthesize(text, voice, self.emotion))))
                finally:
                    pending.put_nowait(None)

            producer = asyncio.create_task(produce())
            try:
                while True:
                    item = await pending.get()
                    if item is None:
                        break
                    text, synth = item
                    if self._interrupted:
                        synth.cancel()
                        continue
                    path = await synth
                    self._saying = [*self._saying[-3:], text]
                    if path and not self._interrupted and await asyncio.to_thread(_player.play, path):
                        logger.info("tts_playback_complete", text=text[:40])
                        continue
                    if path:
                        try:
                            os.remove(path)
                        except Exception:
                            pass
                    if self._interrupted:
                        continue
                    if not re.search(r'[ऀ-෿]', text):
                        await asyncio.to_thread(self._play_sapi, text)
                    else:
                        logger.warning("tts_unavailable_skipping_sentence", text=text[:40])
            except asyncio.CancelledError:
                _player.interrupt()
                raise
            finally:
                producer.cancel()
                while not pending.empty():
                    item = pending.get_nowait()
                    if item:
                        item[1].cancel()

                # Let the OS audio buffer + room echo drain before listening again
                await asyncio.sleep(COOLDOWN_SECONDS)
                self._speech_ended_at = time.monotonic()
                self._is_speaking = False

                await ws_manager.broadcast_typed("tts_playback_complete", {})
                if self._in_conversation:
                    await ws_manager.broadcast_typed("conversation_started", {})
                    await ws_manager.broadcast_typed("status", {"orb_state": "listening"})
                else:
                    await ws_manager.broadcast_typed("status", {"orb_state": "standby"})

    async def speak(self, text: str, language: str = "en", emotion: str = "neutral") -> bytes:
        """Speak a single string (an inline [tone] tag overrides `emotion`)."""
        if not text or not text.strip():
            return b""
        q = asyncio.Queue()
        q.put_nowait(text)
        q.put_nowait(None)
        await self.speak_stream(q, language, emotion)
        return b""

    # ─── VAD Sensitivity ──────────────────────────────────────
    def _update_vad_threshold(self) -> None:
        """Map vad_sensitivity (1-10) to an int16 RMS energy threshold (3.0 … 30.0)."""
        self.vad_threshold = 3.0 + (self.vad_sensitivity - 1) * 3.0
        logger.info("vad_threshold_updated", sensitivity=self.vad_sensitivity,
                     threshold=self.vad_threshold)

    def set_vad_sensitivity(self, value: int) -> bool:
        """Set VAD sensitivity (1=most sensitive, 10=most strict)."""
        value = max(1, min(10, value))
        self.vad_sensitivity = value
        self._update_vad_threshold()
        settings.VAD_SENSITIVITY = value
        return True

    def get_vad_config(self) -> dict:
        """Return current VAD configuration."""
        return {
            "sensitivity": self.vad_sensitivity,
            "threshold": self.vad_threshold,
            "min_threshold": 5.0,
            "max_threshold": 50.0,
            "default_sensitivity": VAD_SENSITIVITY_DEFAULT,
        }

    # ─── Voice management ─────────────────────────────────────
    async def list_voices(self) -> list[dict]:
        """Return available edge-tts voices, cached after first fetch."""
        if self._available_voices is not None:
            return self._available_voices
        try:
            import edge_tts
            voices = await edge_tts.list_voices()
            self._available_voices = [
                {
                    "name": v["ShortName"],
                    "locale": v["Locale"],
                    "gender": v["Gender"],
                    "friendly_name": v["FriendlyName"],
                    "categories": v.get("VoiceTag", {}).get("ContentCategories", []),
                    "personality": v.get("VoiceTag", {}).get("VoicePersonality", ""),
                }
                for v in voices
            ]
            return self._available_voices
        except Exception as e:
            logger.error("voice_list_error", error=str(e))
            return []

    def set_voice(self, voice_name: str, rate: str | None = None, pitch: str | None = None) -> bool:
        """Set the active TTS voice with optional rate/pitch. Returns True if valid."""
        self.selected_voice = voice_name
        if rate is not None:
            self.selected_rate = rate
        if pitch is not None:
            self.selected_pitch = pitch
        settings.TTS_VOICE = voice_name
        logger.info("voice_changed", voice=voice_name, rate=self.selected_rate, pitch=self.selected_pitch)
        return True

    def get_current_voice(self) -> dict:
        """Return current voice info."""
        return {
            "name": self.selected_voice,
            "rate": self.selected_rate,
            "pitch": self.selected_pitch,
        }

    # ─── Lifecycle ──────────────────────────────────────────────
    async def start_listening(self):
        """Start the voice engine (mic capture itself runs in the Electron renderer)."""
        if self.is_listening:
            return

        self.is_listening = True
        self.main_loop = asyncio.get_running_loop()
        logger.info("voice_engine_started", mode="browser_audio_capture")

        asyncio.create_task(self.preload())
        await ws_manager.broadcast_typed("start_listening", {})

    async def stop_listening(self):
        self.is_listening = False
        self._in_conversation = False
        self._is_speaking = False
        _player.interrupt()
        await ws_manager.broadcast_typed("stop_listening", {})
        logger.info("voice_engine_stopped")


# Singleton
voice_engine = VoiceEngine()
