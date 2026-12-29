"""The owner: their name, their documents, and refusing commands from other voices.

Run from backend/:  .venv\\Scripts\\python -m unittest tests.test_owner
"""

import base64
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

from core.owner import Owner  # noqa: E402
from core.voice_engine import VoiceEngine  # noqa: E402
from core.voice_id import voice_id  # noqa: E402

RESUME = "Jo Doe. Studied physics in Oslo. Built a solar car. Speaks Norwegian and English."


def b64(text):
    return base64.b64encode(text.encode()).decode()


class ProfileTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        self.owner = Owner(self.data)

    def test_called_by_the_chosen_name(self):
        self.assertEqual((self.owner.call, self.owner.call_start), ("sir", "Sir"))
        self.assertEqual(self.owner.prompt_block("hi"), "")
        self.owner.update({"name": "Jo Doe", "unknown": "x"})
        self.assertEqual(self.owner.call, "Jo")
        self.owner.update({"call_me": "Captain"})
        again = Owner(self.data)            # after a restart
        self.assertEqual(again.call, "Captain")
        self.assertNotIn("unknown", again.details)
        self.assertIn("Call them Captain, and only that", again.prompt_block("hi"))

    async def test_resume_is_kept_used_and_deleted(self):
        facts = AsyncMock(return_value=(1, True))
        with patch("core.local_llm_client.lm_client.chat", AsyncMock(return_value='["The user studied physics in Oslo."]')), \
                patch("core.long_term_memory.long_term_memory.add", facts):
            note = await self.owner.add_file("..\\..\\resume.txt", b64(RESUME))
        self.assertIn("learned 1", note)
        doc = Owner(self.data).documents[0]
        self.assertEqual(doc["name"], "resume.txt")
        self.assertEqual(facts.call_args.kwargs["source"], f"file:{doc['id']}")
        self.assertIn("solar car", self.owner.prompt_block("write a cover letter for me"))
        self.assertNotIn("solar car", self.owner.prompt_block("open chrome"))
        with patch("core.long_term_memory.long_term_memory.delete_source") as forget:
            self.owner.delete_file(doc["id"])
        forget.assert_called_once_with(f"file:{doc['id']}")
        self.assertEqual(list(self.owner.files.iterdir()), [])

    async def test_saved_even_when_the_model_fails(self):
        with patch("core.local_llm_client.lm_client.chat", AsyncMock(side_effect=OSError)):
            self.assertIn("Saved", await self.owner.add_file("cv.md", b64(RESUME)))
        self.assertEqual(len(self.owner.documents), 1)

    async def test_other_files_are_refused(self):
        await self.owner.add_file("run.exe", b64("x"))
        await self.owner.add_file("empty.txt", "")
        self.assertEqual(self.owner.documents, [])

    def test_damaged_file_is_kept(self):
        self.owner.store.write_text("{oops", encoding="utf-8")
        self.assertEqual(Owner(self.data).call, "sir")
        self.assertTrue((self.data / "owner.damaged").exists())


class OnlyMyVoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.engine = VoiceEngine()
        self.engine.speak, self.engine._activate = AsyncMock(), AsyncMock()
        self.handle = AsyncMock()
        self.check = AsyncMock(return_value="owner")
        self.owner = Owner(Path(tempfile.gettempdir()) / "astryx-none")
        self.owner.details = {"name": "Jo Doe"}
        for p in (patch("core.voice_engine.owner", self.owner), patch.object(voice_id, "_print", [1.0]),
                  patch.object(voice_id, "check", self.check), patch("core.orchestrator.orchestrator.handle_message", self.handle),
                  patch("core.voice_engine.ws_manager.broadcast_typed", AsyncMock()),
                  patch("core.presentation_controller.presentation_controller.try_handle_command", return_value=(False, ""))):
            p.start()
            self.addCleanup(p.stop)

    async def say(self, text, verdict):
        self.check.return_value = verdict
        self.handle.reset_mock()
        self.engine.speak.reset_mock()
        await self.engine._run_command(text, b"\0\0", 16000)
        return self.handle.called, (self.engine.speak.call_args.args[0] if self.engine.speak.called else "")

    async def test_strangers_are_refused(self):
        obeyed, said = await self.say("open the browser", "stranger")
        self.assertFalse(obeyed)
        self.assertIn("You are not my master", said)
        self.assertIn("Jo", said)
        self.assertNotIn("Doe", said)
        self.assertEqual(await self.say("open the browser now", "stranger"), (False, ""), "says it once, not to every sentence")
        self.engine._refused_at = -1e9
        self.assertIn("യജമാനനല്ല", (await self.say("ക്രോം തുറക്കൂ", "stranger"))[1])

    async def test_owner_is_obeyed(self):
        obeyed, _ = await self.say("open the browser", "owner")
        self.assertTrue(obeyed)
        self.assertTrue((await self.say("play music", "short"))[0], "too short, but just recognised")
        self.assertFalse((await self.say("play music", "unclear"))[0], "judged, and not a match")
        self.assertFalse((await self.say("play music", "stranger"))[0], "a stranger right after the owner")
        self.engine._owner_at = -1e9
        obeyed, said = await self.say("play music", "short")
        self.assertFalse(obeyed)
        self.assertIn("full sentence", said)

    async def test_switched_off_or_not_taught(self):
        self.owner.only_me = False
        self.assertTrue((await self.say("open the browser", "stranger"))[0])
        self.owner.only_me = True
        with patch.object(voice_id, "_print", None):
            self.assertTrue((await self.say("open the browser", "stranger"))[0])

    async def test_stranger_cannot_wake_it_with_a_command(self):
        self.check.return_value = "stranger"
        loud = base64.b64encode(b"\x00\x20\x00\xe0" * 24000).decode()
        with patch.object(self.engine, "_name_in", return_value=True), \
                patch.object(self.engine, "_transcribe_pcm", AsyncMock(return_value="Hey Astryx, open the browser")):
            await self.engine.handle_audio_chunk(loud, 16000)
        self.handle.assert_not_called()
        self.engine._activate.assert_not_called()
        self.assertIn("not my master", self.engine.speak.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
