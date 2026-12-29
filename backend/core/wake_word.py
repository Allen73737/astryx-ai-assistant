"""Hears "Astryx" on this computer, without the internet.

A 3.3 M-parameter keyword spotter (sherpa-onnx, about 60 MB of memory). Used by ears.py, which listens while Astryx
is closed, and by core/voice_engine.py, which sends speech to the cloud only after the name was heard here.
The model (17 MB, Apache-2.0) is downloaded once into data/wake/.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
import urllib.request
from collections import deque
from pathlib import Path

import numpy as np

RATE = 16000
DIR = Path(__file__).resolve().parent.parent / "data" / "wake"
_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
_URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{_NAME}.tar.bz2"
_SHA256 = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
_FILES = {p: f"{p}-epoch-12-avg-2-chunk-16-left-64.int8.onnx" for p in ("encoder", "decoder", "joiner")}

# How different accents say the name, in the model's word pieces ("a-strix" is the usual American way)
_NAMES = ("▁AS T RY X", "▁AS T RI X", "▁AS TER I X", "▁AS T RI CK S", "▁AS T RI C S", "▁AS T RI C T S",
          "▁A ▁ST RI C S", "▁A ▁ST RI C T S", "▁A ▁ST RI CK S", "▁O S T RI C S", "▁HE Y ▁ST RI C S",
          "▁HE Y ▁ST RI C T S", "▁HE Y ▁A ▁ST RI KE S", "▁OKAY ▁ST RI C S", "▁THE ▁ST RI C T S",
          "▁HE Y ▁O S T RI C S", "▁HA Y S T RI CK S", "▁JA R VI S")
STRICT, LOOSE = (1.5, 0.2), (2.0, 0.05)      # (boost, threshold)
GAP_S = 0.35                                 # this much quiet starts a new utterance
MAX_LEAD_S = 1.5                             # "Hey Astryx" ends this soon after the voice starts; "…a strict rule" doesn't


def ensure_model() -> None:
    if all((DIR / f).exists() for f in (*_FILES.values(), "tokens.txt")):
        return
    data = urllib.request.urlopen(_URL, timeout=60).read()
    if hashlib.sha256(data).hexdigest() != _SHA256:
        raise ValueError("the wake word model download was damaged")
    DIR.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:bz2") as tar:
        for name in (*_FILES.values(), "tokens.txt"):
            (DIR / name).write_bytes(tar.extractfile(f"{_NAME}/{name}").read())


class WakeWord:
    def __init__(self, tuning: tuple[float, float] = STRICT) -> None:
        import sherpa_onnx
        ensure_model()
        boost, threshold = tuning
        words = DIR / f"names_{threshold}.txt"
        words.write_text("\n".join(f"{n} :{boost} #{threshold} @{i}" for i, n in enumerate(_NAMES)), encoding="utf-8")
        self._kws = sherpa_onnx.KeywordSpotter(
            tokens=str(DIR / "tokens.txt"), keywords_file=str(words), num_threads=1, provider="cpu",
            **{p: str(DIR / f) for p, f in _FILES.items()})
        self.reset()

    def reset(self) -> None:
        self._stream = self._kws.create_stream()
        self._recent: deque[float] = deque(maxlen=30)     # loudness over the last 3 s; the quietest is the room
        self._before: deque[np.ndarray] = deque(maxlen=3)  # the moment before a voice starts
        self._level = 0.0
        self._now = self._voiced_at = self._began_at = 0.0

    def feed(self, x: np.ndarray, anywhere: bool = False) -> bool:
        """~0.1 s of 16 kHz audio (−1…1). True when the name was just called: at the start of an utterance, unless `anywhere`."""
        rms = float(np.sqrt(np.mean(x ** 2)))
        self._now += len(x) / RATE
        self._recent.append(rms)
        if rms > max(3 * min(self._recent), 0.0004):
            if self._now - self._voiced_at > GAP_S:
                self._began_at = self._now - len(x) / RATE
            self._voiced_at = self._now
            self._level = max(rms, self._level * 0.98)
        elif self._now - self._voiced_at > 1.0:      # silence costs nothing
            self._before.append(x)
            return False
        x = np.concatenate([*self._before, x])
        self._before.clear()
        # Laptop microphones can be 100 times quieter than the recordings the model learned from
        gain = min(100.0, max(1.0, 0.08 / self._level)) if self._level else 1.0
        self._stream.accept_waveform(RATE, np.clip(x * gain, -1, 1).astype(np.float32))
        heard = False
        while self._kws.is_ready(self._stream):
            self._kws.decode_stream(self._stream)
            if self._kws.get_result(self._stream):
                self._kws.reset_stream(self._stream)
                heard = heard or anywhere or self._now - self._began_at <= MAX_LEAD_S + 0.4   # 0.4 s: the model's own delay
        return heard

    def in_clip(self, pcm: bytes, rate: int, anywhere: bool = False) -> bool:
        """Was the name in this recording (16-bit mono)?"""
        x = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
        if rate != RATE:
            x = np.interp(np.arange(0, len(x), rate / RATE), np.arange(len(x)), x).astype(np.float32)
        self.reset()
        x = np.concatenate([np.zeros(RATE // 2, np.float32), x, np.zeros(RATE, np.float32)])
        return any([self.feed(x[i:i + 1600], anywhere) for i in range(0, len(x) - 1599, 1600)])
