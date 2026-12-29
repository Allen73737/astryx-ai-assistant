"""Run: backend\\.venv\\Scripts\\python -m unittest discover -s tests   (from backend/). No network needed."""
import asyncio
import os
import sys
import time
import unittest
from unittest import mock

sys.stdout.reconfigure(encoding="utf-8")   # log lines contain Malayalam
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core import malayalam                                               # noqa: E402
from core.approvals import NO_RE, YES_RE                                 # noqa: E402
from core.local_llm_client import LocalLLMClient, estimate_tokens, fit_tokens, recover_tool_call   # noqa: E402
from core.orchestrator import BASE_PROMPT, CODE_AND_AGENT_STYLE, needs_strong_model   # noqa: E402
from core.tool_catalog import TOOL_DOCS, _HINTS, select_tools, tool_help, tools_block   # noqa: E402
from core.tool_registry import tool_registry                             # noqa: E402
from core.voice_engine import is_english, split_pcm, voice_engine        # noqa: E402


class Language(unittest.TestCase):
    def test_manglish(self):
        for t in ("sukhamano", "enthaanu vishesham", "njan veettil pokunnu", "notepad onnu close cheyyamo",
                  "innathe kaalavastha engane und", "ക്രോം തുറക്കൂ"):
            self.assertTrue(malayalam.is_malayalam(t), t)

    def test_english_is_not_manglish(self):
        for t in ("undo that", "undo the last change", "open chrome", "translate this to malayalam", "weather in kollam",
                  "holy mole", "what is guacamole", "tell me about Eda"):
            self.assertFalse(malayalam.is_malayalam(t), t)

    def test_spoken_yes_and_no(self):
        for t in ("അതെ", "ശരി", "ചെയ്തോളൂ", "ശരി, ചെയ്യൂ", "yes", "ok go"):
            self.assertTrue(YES_RE.match(t), t)
        for t in ("വേണ്ട", "ഇല്ല", "no"):
            self.assertTrue(NO_RE.match(t), t)
        for t in ("yesterday", "ശരിയല്ല", "okra"):
            self.assertFalse(YES_RE.match(t), t)


class Hearing(unittest.TestCase):
    PCM = b"\x10\x20" * 16000

    def hear(self, whisper, google, voice="ml-IN-MidhunNeural", **kw):
        g = mock.AsyncMock(return_value=google)
        with mock.patch.object(voice_engine, "_groq_transcribe", mock.AsyncMock(return_value=whisper)), \
                mock.patch.object(voice_engine, "_google_malayalam", g), \
                mock.patch.object(voice_engine, "selected_voice", voice), \
                mock.patch("core.voice_engine.settings.GROQ_API_KEY", "k"):
            return asyncio.run(voice_engine._transcribe_pcm(self.PCM, 16000, apply_learning=False, **kw)), g

    def test_malayalam_uses_google(self):
        self.assertEqual(self.hear(("സുഖമാനോ", "malayalam"), "സുഖമാണോ")[0], "സുഖമാണോ")
        self.assertEqual(self.hear(("ഇന്ന കോച്ചു", "sinhala"), "ഇന്ന് കൊച്ചി", voice="en-US-AvaMultilingualNeural")[0], "ഇന്ന് കൊച്ചി")

    def test_english_uses_whisper(self):
        self.assertEqual(self.hear(("Open Chrome.", "english"), "ഓപ്പൺ ക്രോം")[0], "Open Chrome.")

    def test_falls_back_to_whisper(self):
        self.assertEqual(self.hear(("സുഖമാനോ", "malayalam"), None)[0], "സുഖമാനോ")     # Google unreachable
        self.assertEqual(self.hear(("സുഖമാനോ", "malayalam"), "")[0], "")              # Google heard no words

    def test_noise_stays_silent(self):
        self.assertEqual(self.hear(("", "noise"), "")[0], "")

    def test_wake_listening_never_reaches_google(self):
        _, g = self.hear(("സുഖമാനോ", "malayalam"), "x", malayalam=False)
        g.assert_not_called()

    def test_split_keeps_all_audio(self):
        pcm = os.urandom(16000 * 2 * 60)
        parts = split_pcm(pcm, 16000)
        self.assertEqual(b"".join(parts), pcm)
        self.assertTrue(all(len(p) <= 25 * 32000 for p in parts))

    def test_is_english(self):
        self.assertTrue(is_english("What’s the time?", "english"))
        self.assertFalse(is_english("സുഖമാണോ", "english"))


class Prompt(unittest.TestCase):
    def test_every_documented_tool_exists_and_is_reachable(self):
        self.assertFalse(set(TOOL_DOCS) - set(tool_registry.tools))
        self.assertFalse(set(_HINTS) - set(TOOL_DOCS))
        block = tools_block("hi")
        self.assertFalse([t for t in TOOL_DOCS if t not in block])

    def test_prompt_is_small(self):
        self.assertLess(estimate_tokens(BASE_PROMPT + tools_block("hi") + CODE_AND_AGENT_STYLE), 1200)

    def test_selection(self):
        self.assertIn("PPT", select_tools("make a presentation about Kerala"))
        self.assertIn("CALENDAR", select_tools("move it to 5", "add a meeting at 4"))
        self.assertIn("<PPT>", asyncio.run(tool_help("PPT")))

    def test_model_choice(self):
        for t in ("hi", "open spotify", "what time is it"):
            self.assertFalse(needs_strong_model(t), t)
        for t in ("explain how black holes form", "fix this python bug", "compare the two plans",
                  "undo that last change", "remind me at 8", "please add milk to my list"):
            self.assertTrue(needs_strong_model(t), t)


class LostActions(unittest.TestCase):
    def test_rejected_native_call_becomes_the_tag(self):
        err = {"code": "tool_use_failed", "failed_generation":
               '{"name": "ROUTINE", "arguments": {"action":"add","when":"tomorrow at 8am","what":"wake up"}}'}
        self.assertEqual(recover_tool_call(err), "<ROUTINE>add|tomorrow at 8am|wake up</ROUTINE>")

    def test_half_formed_calls_seen_in_practice(self):
        for gen, want in (('{"name": "ROUTINE", "arguments": list}', "<ROUTINE>list</ROUTINE>"),
                          ('{"name": "ROUTINE", "arguments": <ROUTINE>add|6pm|Buy milk</ROUTINE>}', "<ROUTINE>add|6pm|Buy milk</ROUTINE>")):
            self.assertEqual(recover_tool_call({"code": "tool_use_failed", "failed_generation": gen}), want)

    def test_same_reminder_is_added_once(self):
        run, done = mock.AsyncMock(return_value=" ok"), set()
        with mock.patch.object(tool_registry, "_run_one", run):
            for word in ("എഴുന്നേല്\u200dക്കുക", "എഴുന്നേൽക്കുക"):
                asyncio.run(tool_registry.process_response(f"<ROUTINE>add|8am|{word}</ROUTINE>", done=done))
        self.assertEqual(run.await_count, 1)

    def test_unknown_or_broken_calls_are_ignored(self):
        for gen in ('{"name": "rm_rf", "arguments": {}}', "not json", "", '{"name": "CMD", "arguments": {"c": "</CMD><CMD>"}}'):
            self.assertEqual(recover_tool_call({"code": "tool_use_failed", "failed_generation": gen}), "", gen)
        self.assertEqual(recover_tool_call({"code": "other"}), "")


class VoiceFallback(unittest.TestCase):
    def test_failing_voice_is_replaced_and_then_skipped(self):
        used = []

        class Fake:
            def __init__(self, text, voice, **kw):
                self.voice = voice
                used.append(voice)

            async def stream(self):
                if "Multilingual" in self.voice:
                    raise RuntimeError("No audio was received")
                yield {"type": "audio", "data": b"x"}
        with mock.patch("edge_tts.Communicate", Fake), mock.patch.object(voice_engine, "_voice_down_until", {}), \
                mock.patch.object(voice_engine, "_short_clips", {}):
            for text in ("one", "two", "two"):       # the repeated one is not fetched again
                path = asyncio.run(voice_engine._synthesize(text, "en-US-AndrewMultilingualNeural"))
                self.assertTrue(path)
                os.remove(path)
        self.assertEqual(used, ["en-US-AndrewMultilingualNeural", "en-US-AndrewNeural", "en-US-AndrewNeural"])


class RateLimits(unittest.TestCase):
    def test_fit_drops_oldest_first(self):
        msgs = [{"role": "system", "content": "s"}] + [
            {"role": r, "content": f"{i} " + "x" * 2000} for i in range(8) for r in ("user", "assistant")
        ] + [{"role": "user", "content": "question"}]
        out = fit_tokens(msgs, 2000)
        self.assertLessEqual(sum(estimate_tokens(m["content"]) for m in out), 2000)
        self.assertEqual((out[0]["content"], out[-1]["content"]), ("s", "question"))
        self.assertTrue(out[-2]["content"].startswith("7 "))

    def test_fit_clips_one_huge_prompt(self):
        out = fit_tokens([{"role": "system", "content": "A" * 40000 + "END"}, {"role": "user", "content": "q"}], 3000)
        self.assertLessEqual(sum(estimate_tokens(m["content"]) for m in out), 3000)
        self.assertTrue(out[0]["content"].endswith("END"))
        self.assertEqual(out[1]["content"], "q")

    def run_chat(self, limited):
        c = LocalLLMClient()
        c.groq_api_key, calls = "k", []

        async def fake(messages, model, *a):
            calls.append(model)
            if model in limited:
                c._note_limits(model, 429, {"retry-after": str(limited.pop(model))})
                return None
            return "ok from " + model
        with mock.patch.object(c, "_attempt_groq_inference", fake), mock.patch.object(c, "_offline", lambda: False):
            t = time.monotonic()
            return asyncio.run(c.chat([{"role": "user", "content": "q"}], model="openai/gpt-oss-120b")), calls, time.monotonic() - t

    def test_limited_model_is_replaced_not_retried(self):
        out, calls, _ = self.run_chat({"openai/gpt-oss-120b": 30})
        self.assertEqual(calls, ["openai/gpt-oss-120b", "openai/gpt-oss-20b"])

    def test_waits_when_all_are_limited(self):
        out, _, took = self.run_chat({m: 1 for m in ("openai/gpt-oss-120b", "openai/gpt-oss-20b", "qwen/qwen3.8-27b")})
        self.assertTrue(out.startswith("ok from"))
        self.assertGreaterEqual(took, 1)


if __name__ == "__main__":
    unittest.main()
