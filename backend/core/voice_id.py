"""Voice ID — only the owner's voice can give commands and approve risky actions out loud.

Taught from a few spoken sentences (Personal or Autopilot panel). After that, commands from other voices are refused
(voice_engine._from_owner; can be switched off), and a spoken "yes" to an approval counts only if the
voice matches; anyone can still say "no", and the buttons on screen always work. An extra check, not a lock: a good
recording of the owner could pass.

Voice print: WeSpeaker ResNet34 (CC-BY-4.0, 26 MB, downloaded once when first taught), run with onnxruntime. The
print is a list of numbers, stored in data/voice_id.json; the recordings are not kept. Everything stays on this PC.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path

import numpy as np
import structlog

logger = structlog.get_logger(__name__)

DATA = Path(__file__).resolve().parent.parent / "data"
MODEL = DATA / "voice_id.onnx"
MODEL_URL = ("https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM/resolve/"
             "f0c48c298fd835726c27956a5d617bad7115627e/voxceleb_resnet34_LM.onnx")
MODEL_SHA = "7bb2f06e9df17cdf1ef14ee8a15ab08ed28e8d0ef5054ee135741560df2ec068"
SAMPLES_NEEDED = 4
MIN_TEACH_S = 1.8
MIN_CHECK_S = 1.2      # of actual speech, to approve something risky
MIN_COMMAND_S = 0.6    # for an everyday command; shorter than this says too little about who is speaking
# Measured on six synthetic voices through a simulated quiet, noisy microphone. "Yes Astryx, go ahead and do it":
# same speaker 0.68 and up, other speakers 0.47 at most. A bare "yes" can't be told apart (0.24 against 0.36).
THRESHOLD = 0.55
# Everyday commands ("Play some music") on 12 synthetic voices: the owner scored 0.44 at worst, others 0.15 typically and
# 0.42 or more in about 1% of tries (never 0.55). Two pairs of near-identical voices did pass for each other.
# Between the two limits it could be either, so it isn't treated as a stranger.
STRANGER = 0.42


def _mel_bank(n_mels: int = 80, n_fft: int = 512, rate: int = 16000, low: float = 20.0) -> np.ndarray:
    mel = lambda f: 1127.0 * np.log(1.0 + f / 700.0)   # noqa: E731
    edges = np.linspace(mel(low), mel(rate / 2), n_mels + 2)
    bins = mel(np.arange(n_fft // 2) * rate / n_fft)
    up = (bins - edges[:-2, None]) / (edges[1:-1] - edges[:-2])[:, None]
    down = (edges[2:, None] - bins) / (edges[2:] - edges[1:-1])[:, None]
    return np.maximum(0.0, np.minimum(up, down))


_BANK = _mel_bank()
_WINDOW = np.hamming(400)


def trim(pcm: np.ndarray) -> np.ndarray:
    """Drop the silent parts, so room noise doesn't dilute the voice."""
    n = len(pcm) // 160 * 160
    if n < 1600:
        return pcm[:0]
    level = np.sqrt((pcm[:n].reshape(-1, 160) ** 2).mean(axis=1))
    level = np.convolve(level, np.ones(15) / 15, mode="same")
    keep = level > max(level.max() * 0.08, 1e-9)
    return pcm[:n].reshape(-1, 160)[keep].reshape(-1)


def features(pcm: np.ndarray) -> np.ndarray:
    """80-band log-mel features the way Kaldi computes them (what the model was trained on)."""
    x = pcm.astype(np.float64)
    x = x / max(np.abs(x).max(), 1e-9) * 16000       # the microphone here is very quiet: same level every time
    frames = np.lib.stride_tricks.sliding_window_view(x, 400)[::160].copy()
    frames -= frames.mean(axis=1, keepdims=True)
    frames = np.concatenate([frames[:, :1] * 0.03, frames[:, 1:] - 0.97 * frames[:, :-1]], axis=1) * _WINDOW
    power = np.abs(np.fft.rfft(frames, 512)[:, :256]) ** 2
    mel = np.log(np.maximum(power @ _BANK.T, 1.1920929e-07))
    return (mel - mel.mean(axis=0)).astype(np.float32)


class VoiceID:
    def __init__(self, store: Path = DATA / "voice_id.json") -> None:
        self.store = store
        self._session = None
        self.enrolling = False
        self._samples: list[np.ndarray] = []
        try:
            self._print = np.array(json.loads(store.read_text(encoding="utf-8"))["print"], dtype=np.float32)
        except (OSError, ValueError, KeyError):
            self._print = None

    @property
    def enrolled(self) -> bool:
        return self._print is not None

    def status(self, note: str = "") -> dict:
        return {"enrolled": self.enrolled, "enrolling": self.enrolling, "have": len(self._samples),
                "need": SAMPLES_NEEDED, "note": note}

    async def _model(self) -> None:
        if self._session:
            return
        if not MODEL.exists():
            import aiohttp
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=300)) as s, s.get(MODEL_URL) as r:
                r.raise_for_status()
                data = await r.read()
            if hashlib.sha256(data).hexdigest() != MODEL_SHA:
                raise RuntimeError("the voice model download was damaged")
            tmp = MODEL.with_suffix(".part")
            tmp.write_bytes(data)
            tmp.replace(MODEL)

        def load():
            import onnxruntime as ort
            opts = ort.SessionOptions()
            opts.intra_op_num_threads = 2
            opts.enable_cpu_mem_arena = False      # the PC is short of memory
            return ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])
        self._session = await asyncio.to_thread(load)

    def _embed(self, voice: np.ndarray) -> np.ndarray:
        name = self._session.get_inputs()[0].name
        e = self._session.run(None, {name: features(voice)[None]})[0].reshape(-1)
        return e / np.linalg.norm(e)

    @staticmethod
    def _voice(raw: bytes, rate: int) -> np.ndarray:
        x = np.frombuffer(raw[:len(raw) // 2 * 2], dtype="<i2").astype(np.float32)
        if rate != 16000:
            x = np.interp(np.arange(0, len(x), rate / 16000), np.arange(len(x)), x)
        return trim(x)

    async def begin(self) -> str:
        try:
            await self._model()
        except Exception as e:
            logger.error("voice_id_model_failed", error=str(e)[:150])
            return "I couldn't get the voice model. Check the internet connection and try again."
        self._samples, self.enrolling = [], True
        return f"Say {SAMPLES_NEEDED} different sentences, a few seconds each, in your normal voice."

    async def add_sample(self, raw: bytes, rate: int) -> str:
        voice = self._voice(raw, rate)
        if len(voice) < MIN_TEACH_S * 16000:
            return "A little longer, please: a full sentence."
        e = await asyncio.to_thread(self._embed, voice)
        if self._samples and float(np.mean(self._samples, axis=0) @ e) < THRESHOLD:
            return "That sounded different from the others. Try again, one person only."
        self._samples.append(e)
        if len(self._samples) < SAMPLES_NEEDED:
            return f"Good. {SAMPLES_NEEDED - len(self._samples)} more."
        mean = np.mean(self._samples, axis=0)
        self._print = mean / np.linalg.norm(mean)
        self.store.write_text(json.dumps({"print": [round(float(v), 6) for v in self._print]}), encoding="utf-8")
        self.enrolling, self._samples = False, []
        return "I know your voice now. From now on I only take spoken commands from you."

    async def matches(self, raw: bytes, rate: int) -> bool:
        """True when it's the owner, or nobody has been taught. Unsure or broken counts as no."""
        return await self.check(raw, rate, MIN_CHECK_S) == "owner"

    async def check(self, raw: bytes, rate: int, min_s: float = MIN_COMMAND_S) -> str:
        """"owner" (also when nobody has been taught), "stranger", "unclear", or "short": too little speech to judge."""
        if not self.enrolled:
            return "owner"
        try:
            await self._model()
            voice = self._voice(raw, rate)
            if len(voice) < min_s * 16000:
                return "short"
            score = float(self._print @ await asyncio.to_thread(self._embed, voice))
            logger.info("voice_id_checked", score=round(score, 3))
            return "owner" if score >= THRESHOLD else "stranger" if score < STRANGER else "unclear"
        except Exception as e:
            logger.error("voice_id_failed", error=str(e)[:150])
            return "unclear"

    def forget(self) -> str:
        self._print, self.enrolling, self._samples = None, False, []
        self.store.unlink(missing_ok=True)
        return "Voice print deleted."


voice_id = VoiceID()
