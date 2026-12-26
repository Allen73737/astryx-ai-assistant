"""Undo, self-check, providers, triggers, taught tasks, skills, phone link and talking over Astryx.

Run from backend/:  .venv\\Scripts\\python -m unittest tests.test_autopilot
No AI requests, no network, no real mouse or keyboard input, and none of the user's data files are touched.
"""

import asyncio
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")



class Temp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)


class ProviderTests(unittest.TestCase):
    def test_model_choice(self):
        from core.providers import pick_model
        self.assertEqual(pick_model("gemini", ["gemini-2.5-flash", "gemini-3-flash", "gemini-3-flash-lite", "gemini-3-pro"]), "gemini-3-flash")
        self.assertEqual(pick_model("gemini", ["gemini-3-flash", "gemini-flash-latest"]), "gemini-flash-latest")
        self.assertEqual(pick_model("cerebras", ["llama3.1-8b", "gpt-oss-120b"]), "gpt-oss-120b")
        self.assertEqual(pick_model("openrouter", ["openai/gpt-9", "openai/gpt-oss-120b:free"]), "openai/gpt-oss-120b:free")
        self.assertEqual(pick_model("openrouter", ["openai/gpt-9"]), "")     # never a paid one by accident

    def test_order_and_fallback(self):
        from core import local_llm_client as c
        client = c.LocalLLMClient()
        client.groq_api_key = "k"
        ask = lambda t: client._steps([{"role": "user", "content": t}])     # noqa: E731
        with patch.object(c.providers, "active", return_value=["gemini", "cerebras"]):
            self.assertEqual(ask("hello")[:3], ["groq_primary", "@gemini", "@cerebras"])
            self.assertEqual(ask("സുഖമാണോ")[0], "@gemini")
            self.assertEqual(ask("word " * 9000)[0], "@gemini")       # would be clipped on Groq
            self.assertEqual(ask("hello")[-1], "local_echo_agent")
        with patch.object(c.providers, "active", return_value=[]):
            self.assertFalse([s for s in ask("hello") if s.startswith("@")])

    def test_rate_limits(self):
        from core import local_llm_client as c
        client = c.LocalLLMClient()
        client._note_provider("@gemini", 429, {}, "Quota exceeded: requests per day")
        self.assertGreater(client._cooling("@gemini"), 3000)
        client._note_provider("@mistral", 429, {"retry-after": "7"}, "")
        self.assertLess(client._cooling("@mistral"), 8)


if __name__ == "__main__":
    unittest.main()
