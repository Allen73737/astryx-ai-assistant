"""Isolated audio player for TTS output.

Two modes:
  python play_mp3.py <file>      play one file and exit (legacy)
  python play_mp3.py --serve     persistent worker: reads one file path per stdin line,
                                 plays it, deletes it, and answers "done" on stdout.
                                 Keeps pygame initialised so there is no per-sentence
                                 interpreter start-up / mixer init cost.
"""
import sys
import os
import time
import tempfile

log_file = os.path.join(tempfile.gettempdir(), "astryx_play_mp3.log")


def log(msg: str):
    try:
        with open(log_file, "a", encoding="utf-8") as f:
            f.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _init_pygame():
    import pygame
    try:
        pygame.mixer.init(frequency=24000, buffer=1024)  # edge-tts outputs 24 kHz mono mp3
    except Exception:
        pygame.mixer.init()
    return pygame


def _play_mci(file_path: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        winmm = ctypes.windll.winmm
        alias = f"mp3_{int(time.time() * 1000)}"
        winmm.mciSendStringW(f'open "{file_path}" type mpegvideo alias {alias}', None, 0, None)
        winmm.mciSendStringW(f'play {alias} wait', None, 0, None)
        winmm.mciSendStringW(f'close {alias}', None, 0, None)
        return True
    except Exception as e:
        log(f"MCI playback error: {e}")
        return False


def _play_pygame(pygame, file_path: str) -> bool:
    try:
        pygame.mixer.music.load(file_path)
        pygame.mixer.music.play()
        while pygame.mixer.music.get_busy():
            time.sleep(0.02)
        pygame.mixer.music.unload()
        return True
    except Exception as e:
        log(f"Pygame playback error: {e}")
        return False


def serve():
    pygame = None
    try:
        pygame = _init_pygame()
    except Exception as e:
        log(f"Pygame init failed, using MCI: {e}")
    sys.stdout.write("ready\n")
    sys.stdout.flush()
    for line in sys.stdin:
        path = line.strip()
        if not path:
            continue
        if os.path.exists(path):
            if not (pygame and _play_pygame(pygame, path)):
                _play_mci(path)
            try:
                os.remove(path)
            except Exception:
                pass
        sys.stdout.write("done\n")
        sys.stdout.flush()


def play_once(file_path: str):
    if not os.path.exists(file_path):
        log(f"File not found: {file_path}")
        sys.exit(1)
    played = False
    try:
        pygame = _init_pygame()
        played = _play_pygame(pygame, file_path)
        pygame.mixer.quit()
    except Exception as e:
        log(f"Pygame init error: {e}")
    if not played:
        played = _play_mci(file_path)
    log(f"Finished playback attempt. played={played}")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(0)
    if sys.argv[1] == "--serve":
        serve()
    else:
        play_once(sys.argv[1])
