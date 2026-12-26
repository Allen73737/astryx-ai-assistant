"""Sound Effects Manager — Futuristic audio feedback for JARVIS-X.

Generates and plays high-tech synthesized sound chimes:
- WAKE: Rising dual-tone chime on activation
- LISTEN: Soft harmonic pulse when listening starts
- SUCCESS: Pleasant ascending triad on task completion
- ERROR: Low harmonic pulse on error
- DICTATION_START: Soft double-beep
- DICTATION_STOP: Gentle confirmation click
"""

from __future__ import annotations

import math
import os
import struct
import tempfile
import wave
import asyncio
import structlog

logger = structlog.get_logger(__name__)

SOUND_CACHE_DIR = os.path.join(tempfile.gettempdir(), "jarvis_sounds")
os.makedirs(SOUND_CACHE_DIR, exist_ok=True)


def _generate_wav(filepath: str, duration_sec: float, frequencies: list[tuple[float, float]], sample_rate: int = 44100):
    """Generate a clean sine-wave PCM audio file with smooth attack/decay envelope."""
    num_samples = int(duration_sec * sample_rate)
    with wave.open(filepath, "w") as wav_file:
        wav_file.setnchannels(1)  # Mono
        wav_file.setsampwidth(2)  # 16-bit
        wav_file.setframerate(sample_rate)

        frames = []
        for i in range(num_samples):
            t = i / sample_rate
            sample_val = 0.0
            
            # Sum up frequencies active at time t: (freq, start_time)
            for freq, start in frequencies:
                if t >= start:
                    rel_t = t - start
                    envelope = math.exp(-rel_t * 8.0) * math.sin(math.pi * min(1.0, rel_t * 20.0))
                    sample_val += math.sin(2 * math.pi * freq * rel_t) * envelope

            sample_val = max(-1.0, min(1.0, sample_val * 0.4))
            packed_sample = struct.pack("<h", int(sample_val * 32767))
            frames.append(packed_sample)

        wav_file.writeframes(b"".join(frames))


class SoundEffectsManager:
    def __init__(self):
        self._sounds: dict[str, str] = {}
        self._init_sounds()

    def _init_sounds(self):
        sound_configs = {
            "wake": (0.3, [(523.25, 0.0), (659.25, 0.08), (783.99, 0.16)]),    # C5 -> E5 -> G5
            "listen": (0.2, [(880.0, 0.0), (1046.5, 0.06)]),                  # A5 -> C6
            "success": (0.35, [(523.25, 0.0), (659.25, 0.08), (1046.5, 0.18)]),# C5 -> E5 -> C6
            "error": (0.3, [(220.0, 0.0), (196.0, 0.10)]),                     # A3 -> G3
            "dictation_start": (0.15, [(987.77, 0.0), (1318.5, 0.05)]),        # B5 -> E6
            "dictation_stop": (0.15, [(1318.5, 0.0), (987.77, 0.05)]),         # E6 -> B5
        }

        for name, (dur, freqs) in sound_configs.items():
            path = os.path.join(SOUND_CACHE_DIR, f"{name}.wav")
            if not os.path.exists(path):
                try:
                    _generate_wav(path, dur, freqs)
                except Exception as err:
                    logger.warning("Failed generating sound chime", sound=name, error=str(err))
            self._sounds[name] = path

    def play(self, sound_name: str):
        """Play sound asynchronously in background thread."""
        if sound_name not in self._sounds or not os.path.exists(self._sounds[sound_name]):
            return
        filepath = self._sounds[sound_name]
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._play_file_async(filepath))
        except RuntimeError:
            pass

    async def _play_file_async(self, filepath: str):
        def _run_play():
            try:
                os.environ.setdefault("PYGAME_HIDE_SUPPORT_PROMPT", "1")
                import pygame  # imported on first chime: costs seconds at backend startup
                if not pygame.mixer.get_init():
                    pygame.mixer.init(frequency=44100, size=-16, channels=1, buffer=512)
                sound = pygame.mixer.Sound(filepath)
                sound.set_volume(0.35)
                sound.play()
                pygame.time.wait(int(sound.get_length() * 1000) + 50)
            except Exception as e:
                logger.debug("Playback warning", error=str(e))

        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, _run_play)


sound_effects = SoundEffectsManager()
