"""Calling Astryx: claps, its name, and what counts as heard.

Run from backend/:  .venv\\Scripts\\python -m unittest tests.test_calling
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from core import wake_word  # noqa: E402
from core.tool_registry import tool_registry  # noqa: E402
from core.voice_engine import VoiceEngine, strip_emotion_tags  # noqa: E402
from ears import Claps  # noqa: E402

RATE = 16000


def bangs(times, low=False, seed=1):
    """Short bursts at these moments in a quiet room; low=True gives a knock on wood instead of a clap."""
    rng = np.random.default_rng(seed)
    x, t = rng.normal(0, 0.001, 3 * RATE), np.arange(RATE // 8) / RATE
    tone = np.sin(2 * np.pi * 180 * t) if low else rng.normal(size=len(t))
    for at in times:
        i = int(at * RATE)
        x[i:i + len(t)] += 0.4 * tone * np.exp(-t / 0.01)
    return x.astype(np.float32)


def heard(x):
    claps = Claps()
    return any([claps.feed(x[i:i + 1600]) for i in range(0, len(x) - 1599, 1600)])


class ClapTests(unittest.TestCase):
    def test_only_two_claps_count(self):
        self.assertTrue(heard(bangs([1.0, 1.4])))
        self.assertFalse(heard(bangs([1.0])))
        self.assertFalse(heard(bangs([1.0, 1.25, 1.5, 1.75, 2.0])), "applause")
        self.assertFalse(heard(bangs([0.8, 2.2])), "too far apart")
        self.assertFalse(heard(bangs([1.0, 1.4], low=True)), "a knock")


class HearingTests(unittest.IsolatedAsyncioTestCase):
    async def transcribe(self, whisper, google):
        engine = VoiceEngine()
        with patch.object(engine, "_groq_transcribe", AsyncMock(return_value=whisper)), \
                patch.object(engine, "_google_malayalam", AsyncMock(return_value=google)), \
                patch("core.voice_engine.settings.GROQ_API_KEY", "k"):
            return await engine._transcribe_pcm(b"\0\0" * RATE, RATE, apply_learning=False)

    async def test_noise_is_not_a_command(self):
        self.assertEqual(await self.transcribe(("ആകാം.", "malayalam"), None), "")             # Whisper echoing its prompt
        self.assertEqual(await self.transcribe(("പ്പിനിനിന്നിന് അക്കിനിന്നിന്.", "malayalam"), ""), "")
        self.assertEqual(await self.transcribe(("സമയം എത്രയായി", "malayalam"), None), "സമയം എത്രയായി")   # Google unreachable
        self.assertEqual(await self.transcribe(("സമയം", "malayalam"), "സമയം എത്രയായി"), "സമയം എത്രയായി")
        self.assertEqual(await self.transcribe(("Open Chrome", "english"), ""), "Open Chrome")

    async def test_room_talk_stays_here(self):
        engine = VoiceEngine()
        engine.vad_threshold = 0
        audio = "AAAA" * 8000
        with patch.object(engine, "_transcribe_pcm", AsyncMock(return_value="")) as cloud, patch.object(engine, "_activate", AsyncMock()) as activate:
            for in_clip, sent, woken in ((False, 0, 0), (True, 0, 1), (None, 1, 1)):
                engine._last_activation_at = -1e9
                engine._speech_ended_at = -1e9
                with patch.object(engine, "_name_in", return_value=in_clip):
                    await engine.handle_audio_chunk(audio, RATE)
                self.assertEqual((cloud.await_count, activate.await_count), (sent, woken), in_clip)

    def test_reply_is_clean(self):
        self.assertEqual(strip_emotion_tags("]  [warm] Hello\n]  Done [1]"), "Hello\nDone [1]")
        self.assertEqual(strip_emotion_tags("ഫയൽ, 아니면 ചിത്രം"), "ഫയൽ, അല്ലെങ്കിൽ ചിത്രം")
        self.assertEqual(tool_registry.calls_in(tool_registry.normalize_calls("[search]tech news[/search]")), (("SEARCH", "tech news"),))


class WakeRouteTests(unittest.TestCase):
    def test_web_pages_cannot_wake(self):
        from fastapi.testclient import TestClient
        import main
        client = TestClient(main.app, client=("127.0.0.1", 5000))       # no "with": the services don't start
        with patch.object(main.voice_engine, "handle_clap", AsyncMock()) as clap:
            self.assertEqual(client.post("/wake", headers={"origin": "https://example.com"}).status_code, 403)
            self.assertEqual(TestClient(main.app, client=("192.168.1.9", 5000)).post("/wake").status_code, 403)
            clap.assert_not_called()
            self.assertEqual(client.post("/wake").status_code, 200)
            clap.assert_called_once()


@unittest.skipUnless((wake_word.DIR / "tokens.txt").exists(), "wake word model not downloaded yet")
class NameTests(unittest.TestCase):
    def test_noise_is_not_the_name(self):
        x = (np.random.default_rng(0).normal(0, 0.05, 2 * RATE) * 32767).astype(np.int16)
        self.assertFalse(wake_word.WakeWord().in_clip(x.tobytes(), RATE))


if __name__ == "__main__":
    unittest.main()
