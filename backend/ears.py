"""Astryx's ears — the small program that is always on, so Astryx can be called when it is closed.

Started with Windows by Start_Jarvis_Background.vbs. It opens Astryx hidden once, then listens for two claps and,
while Astryx is not running, for its name. Everything is decided on this computer; no audio is stored or sent.

Off switch: "Always listen" in Astryx's tray menu removes the start-up shortcut, and this program then ends.
"""

from __future__ import annotations

import ctypes
import logging
import os
import queue
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import winsound
from logging.handlers import RotatingFileHandler
from pathlib import Path

import numpy as np

BACKEND = Path(__file__).resolve().parent
APP = BACKEND.parent
STARTUP = Path(os.environ["APPDATA"]) / "Microsoft/Windows/Start Menu/Programs/Startup/Jarvis_Background.lnk"
RATE, BLOCK = 16000, 1600      # 0.1 s
PORT = 8002
log = logging.getLogger("ears")


class Claps:
    """Exactly two claps: sudden, broadband, short and equally loud, with quiet before, between and after."""

    FRAME = 160                    # 10 ms
    MIN_PEAK = 0.03
    GAP = (15, 80)                 # frames between the two
    QUIET = 40                     # frames of nothing else before and after

    def __init__(self) -> None:
        self._t = 0
        self._floor = 0.002        # room noise, as a frame peak
        self._last = [0.0] * 3     # the previous frames' peaks
        self._hits: list[tuple[int, float, bool]] = []     # (time, peak, sounds like a clap)
        self._tail: list[np.ndarray] = []

    def feed(self, x: np.ndarray) -> bool:
        found = False
        for i in range(0, len(x) - self.FRAME + 1, self.FRAME):
            found = self._frame(x[i:i + self.FRAME]) or found
        return found

    def _frame(self, f: np.ndarray) -> bool:
        self._t += 1
        peak = float(np.abs(f).max())
        if self._tail:
            self._tail.append(f)
            if len(self._tail) == 13:
                self._judge()
        elif peak > max(self.MIN_PEAK, 7 * self._floor) and peak > 3 * max(self._last):
            self._hits.append((self._t, peak, False))
            self._tail = [f]
        self._last = [*self._last[1:], peak]
        self._floor += (peak - self._floor) * (0.05 if peak < self._floor else 0.003)
        self._hits = [h for h in self._hits if self._t - h[0] < 200]
        if len(self._hits) < 2 or self._t - self._hits[-1][0] != self.QUIET:
            return False
        (t1, p1, ok1), (t2, p2, ok2) = self._hits[-2:]
        alone = len(self._hits) == 2 or t1 - self._hits[-3][0] > self.QUIET
        return ok1 and ok2 and alone and self.GAP[0] <= t2 - t1 <= self.GAP[1] and max(p1, p2) < 4 * min(p1, p2)

    def _judge(self) -> None:
        """130 ms after a bang: a clap has died away and is mostly above 1 kHz; a knock is low, a voice goes on."""
        frames, self._tail = self._tail, []
        x = np.concatenate(frames[:4])
        power = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
        high = power[int(1000 * len(x) / RATE):].sum() / (power.sum() + 1e-12)
        faded = np.abs(np.concatenate(frames[10:])).max() < 0.25 * np.abs(x).max()
        t, peak, _ = self._hits[-1]
        clap = bool(high > 0.6 and faded)
        log.info("bang: loudness %.2f, high %.2f, faded %s", peak, high, faded)      # to tune this without recording anything
        self._hits[-1] = (t, float(max(peak, np.abs(x).max())), clap)


def running() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.3).close()
        return True
    except OSError:
        return False


def launch(how: str) -> None:
    env = {k: v for k, v in os.environ.items() if k != "ELECTRON_RUN_AS_NODE"}
    exe = APP / "node_modules/electron/dist/electron.exe"
    subprocess.Popen([str(exe), str(APP), how], cwd=APP, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL, creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP)
    log.info("opened Astryx %s", how)


def call() -> None:
    """Bring Astryx up. A second copy never starts: Astryx passes the call on to the one that is running."""
    winsound.MessageBeep(winsound.MB_OK)
    try:
        urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}/wake", method="POST"), timeout=3).close()
    except OSError:
        launch("--summon")


class Ears:
    def __init__(self) -> None:
        self.up = running()
        self._claps, self._name = Claps(), None
        self._called_at = 0.0

    def watch_app(self) -> None:
        while True:
            self.up = running()
            time.sleep(2)

    def heard(self, x: np.ndarray) -> str:
        """'claps', 'name' or ''."""
        if self._claps.feed(x):
            return "claps"
        if self.up:
            self._name = None          # Astryx listens for its name itself; give the memory back
        else:
            if self._name is None:
                from core.wake_word import WakeWord
                self._name = WakeWord()
            if self._name.feed(x):
                return "name"
        return ""

    def listen(self) -> None:
        """One microphone session; returns when the microphone goes away (unplugged, sleep) or listening is switched off."""
        import pyaudio
        audio, blocks = pyaudio.PyAudio(), queue.Queue(maxsize=50)

        def on_audio(data, *_):
            if not blocks.full():
                blocks.put_nowait(data)
            return None, pyaudio.paContinue
        stream = None
        try:
            stream = audio.open(format=pyaudio.paInt16, channels=1, rate=RATE, input=True, frames_per_buffer=BLOCK,
                                stream_callback=on_audio)
            log.info("listening")
            while STARTUP.exists():
                x = np.frombuffer(blocks.get(timeout=5), np.int16).astype(np.float32) / 32768
                what = self.heard(x)
                if what and time.monotonic() - self._called_at > 4:
                    self._called_at = time.monotonic()
                    log.info("called by %s", what)
                    threading.Thread(target=call, daemon=True).start()
        finally:
            if stream:
                stream.close()
            audio.terminate()


def main() -> None:
    log.setLevel(logging.INFO)
    handler = RotatingFileHandler(BACKEND / "ears.log", maxBytes=200_000, backupCount=1, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
    log.addHandler(handler)
    ctypes.windll.kernel32.CreateMutexW(None, False, "AstryxEars")
    if ctypes.windll.kernel32.GetLastError() == 183:       # already listening
        return
    ears = Ears()
    if not ears.up and "--no-app" not in sys.argv:
        launch("--hidden")
    threading.Thread(target=ears.watch_app, daemon=True).start()
    while STARTUP.exists():
        try:
            ears.listen()
        except Exception as e:      # no microphone right now, or the model couldn't be downloaded yet
            log.warning("%s: %s", type(e).__name__, str(e)[:200])
            time.sleep(5)
    log.info("switched off")


if __name__ == "__main__":
    main()
