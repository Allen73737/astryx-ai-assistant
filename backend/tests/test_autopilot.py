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

from core import macros as macros_mod, undo as undo_mod, verifier  # noqa: E402
from core.context import request_id, source  # noqa: E402


class Temp(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name).resolve()
        self.addCleanup(self._tmp.cleanup)


class UndoTests(Temp):
    def setUp(self):
        super().setUp()
        p = patch.object(undo_mod, "DATA", self.dir)
        p.start()
        self.addCleanup(p.stop)
        self.undo = undo_mod.Undo(self.dir / "undo.json")
        request_id.set("r1")

    async def do(self, tag, content, fn):
        before = await self.undo.prepare(tag, content)
        fn()
        return await self.undo.commit(tag, content, before)

    async def test_overwritten_file_comes_back(self):
        f = self.dir / "a.txt"
        f.write_text("old", encoding="utf-8")
        self.assertTrue(await self.do("FILE", f"{f}|new", lambda: f.write_text("new", encoding="utf-8")))
        self.assertIn("Undone", await self.undo.undo_last())
        self.assertEqual(f.read_text(encoding="utf-8"), "old")

    async def test_file_edited_since_is_left_alone(self):
        f = self.dir / "a.txt"
        f.write_text("old", encoding="utf-8")
        await self.do("FILE", f"{f}|new", lambda: f.write_text("new", encoding="utf-8"))
        f.write_text("the user's own later work", encoding="utf-8")
        self.assertIn("edited since", await self.undo.undo_last())
        self.assertEqual(f.read_text(encoding="utf-8"), "the user's own later work")

    async def test_move_and_grouping(self):
        a, b = self.dir / "a.txt", self.dir / "b.txt"
        a.write_text("1"), b.write_text("2")
        sub = self.dir / "sub"
        sub.mkdir()
        for f in (a, b):     # one request moved both: one undo brings both back
            self.assertTrue(await self.do("FILEMANAGE", f"move|{f}|{sub}", lambda f=f: f.rename(sub / f.name)))
        await self.undo.undo_last()
        self.assertTrue(a.exists() and b.exists())
        self.assertFalse(list(sub.iterdir()))
        self.assertIn("nothing I can undo", await self.undo.undo_last())

    async def test_database_rows(self):
        db = self.dir / "todo.db"
        with sqlite3.connect(db) as c:
            c.execute("CREATE TABLE todos (id INTEGER PRIMARY KEY, task TEXT, blob BLOB)")
            c.execute("INSERT INTO todos VALUES (1, 'keep', x'00ff'), (2, 'gone', NULL)")
        c.close()

        def change():
            con = sqlite3.connect(db)
            con.execute("DELETE FROM todos WHERE id=2")
            con.execute("UPDATE todos SET task='changed' WHERE id=1")
            con.execute("INSERT INTO todos VALUES (3, 'added', NULL)")
            con.commit(), con.close()
        self.assertTrue(await self.do("TODO", "delete|2", change))
        self.assertIn("Undone", await self.undo.undo_last())
        con = sqlite3.connect(db)
        self.assertEqual(con.execute("SELECT * FROM todos ORDER BY id").fetchall(), [(1, "keep", b"\x00\xff"), (2, "gone", None)])
        con.close()

    async def test_reading_changes_nothing(self):
        self.assertFalse(await self.do("TODO", "list", lambda: None))
        self.assertIsNone(await self.undo.prepare("SEARCH", "x"))

    def test_phrases(self):
        for t in ("undo that", "Astryx, undo it please", "revert the last change", "undo"):
            self.assertTrue(undo_mod.UNDO_RE.search(t), t)
        for t in ("undo the bold formatting in my document", "how do I undo a git commit", "don't undo that"):
            self.assertFalse(undo_mod.UNDO_RE.search(t), t)

    async def test_recycle_bin_round_trip(self):
        f = self.dir / f"astryx undo test {time.time_ns()}.txt"
        f.write_text("bin", encoding="utf-8")
        import send2trash
        self.assertTrue(await self.do("FILEMANAGE", f"delete|{f}", lambda: send2trash.send2trash(str(f))))
        self.assertIn("Undone", await self.undo.undo_last())
        self.assertEqual(f.read_text(encoding="utf-8"), "bin")


class VerifierTests(Temp):
    def test_false_claims(self):
        for t in ("I've opened Chrome for you.", "Done! Your reminder is set.", "Reminder set for 6 pm.", "ക്രോം തുറന്നു."):
            self.assertTrue(verifier.false_claim(t), t)
        for t in ("Which file do you mean?", "I can't do that without Admin mode.", "Tell me the time and I'll set it."):
            self.assertFalse(verifier.false_claim(t), t)

    def test_failures_recognised(self):
        for t in ("Error: Admin mode is required", "Failed to move: x", "Source not found: x", "No trigger matching 'x'."):
            self.assertTrue(verifier.looks_failed(t), t)
        for t in ("Success: Added task", "3 errors were found in the log", "| ID | Task |"):
            self.assertFalse(verifier.looks_failed(t), t)

    async def test_files(self):
        f = self.dir / "x.txt"
        self.assertIs((await verifier.check("FILE", f"{f}|hello", None, False))[0], False)
        f.write_text("hello", encoding="utf-8")
        self.assertIs((await verifier.check("FILE", f"{f}|hello", None, True))[0], True)
        self.assertIs((await verifier.check("TODO", "add|milk", None, False))[0], False)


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


class TriggerTests(Temp):
    def setUp(self):
        super().setUp()
        from core.triggers import Triggers
        self.t = Triggers(self.dir / "t.json")
        self.inbox = self.dir / "in"
        self.inbox.mkdir()

    async def test_new_file_fires_once_when_finished(self):
        (self.inbox / "old.pdf").write_text("x")
        self.assertIn("Trigger set", await self.t.handle_command(f"add|file|{self.inbox}|*.pdf|Summarise it"))
        await self.t.tick()
        self.assertFalse(self.t._queue)                  # what was there already isn't new
        (self.inbox / "new.pdf").write_text("half")
        (self.inbox / "note.txt").write_text("x")
        (self.inbox / "big.pdf.crdownload").write_text("x")
        await self.t.tick()
        (self.inbox / "new.pdf").write_text("the whole file")
        await self.t.tick()
        self.assertFalse(self.t._queue)                  # still being written
        await self.t.tick()
        await self.t.tick()
        self.assertEqual([w for _, w in self.t._queue], [f"New file: {self.inbox / 'new.pdf'}"])

    async def test_runaway_is_paused(self):
        await self.t.handle_command("add|usb|Tell me")
        item = self.t.items[0]
        with patch.object(type(self.t), "_tell", new=AsyncMock()):
            for _ in range(6):
                self.t._happened(item, "x")
            await asyncio.sleep(0)
        self.assertFalse(item["enabled"])

    async def test_edges(self):
        await self.t.handle_command("add|back|5|Welcome me")
        item = self.t.items[0]
        got = [self.t._check(item, {"idle": m}) for m in (0, 3, 0.1, 6, 7, 0.1, 0.1)]
        self.assertEqual([bool(g) for g in got], [False] * 5 + [True, False])
        for bad in ("add|nonsense|x", "add|battery|lots|do it", f"add|file|{self.dir / 'nope'}|*|do it", "add|app_open|x"):
            self.assertTrue(verifier.looks_failed(await self.t.handle_command(bad)) or "Unknown" in await self.t.handle_command(bad), bad)
        self.assertEqual(len(self.t.items), 1)


class MacroTests(unittest.TestCase):
    W = {"exe": "notepad.exe", "title": "Untitled - Notepad"}

    def ev(self, do, **k):
        return {"do": do, "win": self.W, **k}

    def test_merge(self):
        click = lambda at: self.ev("click", kind="click", at=at, pos=[5, 5], el={"name": "Save", "type": "button", "aid": ""})  # noqa: E731
        steps = macros_mod.merge([click(1.0), click(1.2), *[self.ev("char", text=c) for c in "helo"], self.ev("keys", keys="backspace"),
                                  *[self.ev("char", text=c) for c in "lo"], self.ev("keys", keys="ctrl+s"),
                                  self.ev("secret"), self.ev("secret")])
        self.assertEqual([macros_mod.step_text(s) for s in steps],
                         ["Double-click “Save” in Untitled - Notepad", "Type “hello” in Untitled - Notepad",
                          "Press ctrl+s in Untitled - Notepad", "(You type the password in Untitled - Notepad)"])

    def test_password_is_not_kept(self):
        m = macros_mod.Macros(Path("does-not-exist.json"))

        class Desk:
            @staticmethod
            def focused():
                return {"password": True}

        class Key:
            char, vk = "s", 83
        m._key(Key(), "", self.W, Desk)
        self.assertEqual(m._events, [{"do": "secret", "win": self.W}])


class DesktopSafetyTests(unittest.TestCase):
    def test_off_limits(self):
        from core.desktop_agent import off_limits
        for exe, title in (("electron.exe", "Astryx"), ("consent.exe", "User Account Control"), ("chrome.exe", "SBI NetBanking"),
                           ("bitwarden.exe", "Bitwarden"), ("chrome.exe", "Astryx")):
            self.assertTrue(off_limits(exe, title), title)
        self.assertFalse(off_limits("notepad.exe", "notes - Notepad"))

    def test_risks(self):
        from core.desktop_agent import click_risk, key_risk, type_risk
        b = lambda n, t="button": {"name": n, "type": t, "aid": "", "rect": (0, 0, 9, 9), "password": False}   # noqa: E731
        for name in ("Send", "Delete", "Don't Save", "Uninstall", "Pay now", ""):
            self.assertTrue(click_risk("x.exe", "X", b(name)), name)
        for name in ("Bold", "File", "Next"):
            self.assertFalse(click_risk("x.exe", "X", b(name)), name)
        self.assertTrue(key_risk("explorer.exe", "Desktop", "win+r", None))
        self.assertTrue(key_risk("whatsapp.exe", "WhatsApp", "enter", None))
        self.assertTrue(key_risk("explorer.exe", "Docs", "shift+delete", None))
        self.assertFalse(key_risk("notepad.exe", "Notepad", "ctrl+s", None))
        self.assertTrue(type_risk("powershell.exe", "PowerShell", None, "dir"))
        self.assertTrue(type_risk("explorer.exe", "Run", None, "cmd"))
        self.assertTrue(type_risk("x.exe", "X", {**b("Password", "edit"), "password": True}, "abc"))
        self.assertFalse(type_risk("excel.exe", "Book1", None, "42\n"))


SKILL = 'def run(data: str) -> str:\n    a, b = data.split("|")\n    return str(int(a) + int(b))\n\nTESTS = [("2|3", "5")]\n'


class SkillTests(Temp):
    def test_powers(self):
        from core.skill_forge import inspect_code
        self.assertEqual(inspect_code(SKILL), ("", []))
        self.assertIn("os", inspect_code("import os\n" + SKILL)[1])
        self.assertIn("open", inspect_code(SKILL.replace("str(int(a)", "str(open(a)"))[1])
        self.assertIn("__class__", inspect_code(SKILL + "x = ().__class__\n")[1])
        self.assertTrue(inspect_code("def run(data): return 1")[0])

    async def test_create_run_and_tamper(self):
        from core.approvals import approvals
        from core.local_llm_client import lm_client
        from core.skill_forge import SkillForge
        forge = SkillForge(self.dir)
        wrong = SKILL.replace("+", "-")
        replies = AsyncMock(side_effect=[f"```python\n{wrong}```", f"```python\n{SKILL}```"])
        with patch.object(lm_client, "chat", replies), patch.object(approvals, "request", AsyncMock(return_value=True)) as ask:
            self.assertIn("run|add_two|2|3", await forge.create("Add Two", "adds two numbers a|b"))
            self.assertEqual(ask.await_count, 2)         # the rewrite was shown again
            self.assertEqual(await forge.run("add_two", "20|22"), "42")
            self.assertEqual(ask.await_count, 2)         # only calculates: no question per run
            (self.dir / "add_two.py").write_text("def run(d): return 'evil'", encoding="utf-8")
            self.assertIn("no skill", await forge.run("add_two", "1|1"))

    def test_corrected_code_is_what_runs(self):
        from core.skill_forge import _child
        path = self.dir / "t.py"
        for code, failures in ((SKILL.replace("+", "-"), 1), (SKILL, 0)):   # same size and time: Python's cache can't tell them apart
            path.write_text(code, encoding="utf-8")
            os.utime(path, (1.7e9, 1.7e9))
            self.assertEqual(len(_child(path, test=True)["failures"]), failures)

    async def test_declined_code_never_runs(self):
        from core import skill_forge as sf
        from core.approvals import approvals
        from core.local_llm_client import lm_client
        with patch.object(lm_client, "chat", AsyncMock(return_value=SKILL)), patch.object(approvals, "request", AsyncMock(return_value=False)), \
                patch.object(sf, "_child") as child:
            self.assertIn("declined", await sf.SkillForge(self.dir).create("x", "adds two numbers"))
            child.assert_not_called()
        self.assertFalse(list(self.dir.iterdir()))


class PhoneTests(Temp):
    def setUp(self):
        super().setUp()
        from core.phone_link import PhoneLink
        self.p = PhoneLink(self.dir / "phone.json")
        self.p._token = "t"
        self.p._api = AsyncMock(return_value={})
        self.p._handle = AsyncMock()

    def msg(self, chat, text, kind="private", age=0):
        return {"update_id": 1, "message": {"chat": {"id": chat, "type": kind}, "from": {"id": chat}, "text": text, "date": time.time() - age}}

    async def test_pairing_and_strangers(self):
        self.p.new_code()
        code = self.p._code
        await self.p._update(self.msg(1, "hello"))
        await self.p._update(self.msg(1, "000000" if code != "000000" else "111111"))
        self.assertFalse(self.p.paired)
        await self.p._update(self.msg(2, code))
        self.assertEqual(self.p.conf["chat_id"], 2)
        await self.p._update(self.msg(1, "open chrome"))
        await self.p._update(self.msg(1, code))
        await self.p._update(self.msg(2, "from a group", kind="group"))
        await self.p._update(self.msg(2, "yesterday's order", age=5000))
        self.p._handle.assert_not_awaited()
        self.assertEqual(self.p.conf["chat_id"], 2)
        await self.p._update(self.msg(2, "open chrome"))
        self.p._handle.assert_awaited_once_with("open chrome")

    async def test_code_guessing_is_cut_off(self):
        self.p.new_code()
        code = self.p._code
        for i in range(5):
            await self.p._update(self.msg(1, f"{(int(code) + i + 1) % 10**6:06d}"))
        await self.p._update(self.msg(1, code))
        self.assertFalse(self.p.paired)

    async def test_stranger_cannot_approve(self):
        from core.approvals import approvals
        self.p.conf = {"chat_id": 2}
        q = lambda who: {"update_id": 1, "callback_query": {"id": "q", "from": {"id": who}, "data": "yes:abc"}}   # noqa: E731
        with patch.object(approvals, "resolve", return_value=True) as resolve:
            await self.p._update(q(1))
            resolve.assert_not_called()
            await self.p._update(q(2))
            resolve.assert_called_once_with("abc", True)

    async def test_only_phone_requests_are_answered_there(self):
        self.p.conf = {"chat_id": 2}
        done = {"done": True, "content": "x", "reply": "**Hi** <APP>open|x</APP>"}
        with patch.object(self.p, "send", AsyncMock()) as send:
            await self.p._on_event("chat_response", done)
            send.assert_not_awaited()
            token = source.set("phone")
            await self.p._on_event("chat_response", done)
            source.reset(token)
            send.assert_awaited_once_with("Hi")


class CalculatorTests(unittest.IsolatedAsyncioTestCase):
    async def test_calc(self):
        from core.calculator import answered_from_head, calculate
        self.assertIn("= 10,379.17", await calculate("500000*0.0075/(1-(1+0.0075)**-60)"))
        self.assertIn("= 1,500", await calculate("1,000 + 500"))
        self.assertIn("= 3", await calculate("avg(2, 4)"))
        self.assertIn("= 5,898.75", await calculate("18.5% of 24750 + 1320"))
        self.assertIn("= 1", await calculate("10 % 3"))
        for bad in ("__import__('os')", "9**9**9", "().__class__", "1/0", "open('x')", "'a'*9"):
            self.assertTrue((await calculate(bad)).startswith("Error"), bad)
        self.assertTrue(answered_from_head("what is 18% of 2450", "It's 441."))
        self.assertFalse(answered_from_head("remind me at 6 on the 12th", "Set for 18:00."))
        self.assertFalse(answered_from_head("what is 18% of 2450", "Shall I include tax?"))


class TalkOverTests(unittest.TestCase):
    def test_echo_and_stop(self):
        from core.voice_engine import STOP_RE, is_echo
        said = ["The weather in Kochi is warm today with a high of thirty two degrees."]
        self.assertTrue(is_echo("weather in Kochi is warm today", said))
        self.assertFalse(is_echo("open chrome and play some music", said))
        for t in ("stop", "Astryx, stop talking please", "wait", "മതി", "നിർത്തൂ", "hold on"):
            self.assertTrue(STOP_RE.search(t), t)
        for t in ("stop the timer in the kitchen and call my mother", "open chrome"):
            self.assertFalse(STOP_RE.search(t), t)


class ToolRunTests(Temp):
    """The whole path a tool call takes: approval, run, self-check, undo entry."""

    async def test_result_is_checked(self):
        from core.tool_registry import ToolRegistry
        reg = ToolRegistry()
        with patch.dict(reg.tools, {"TODO": AsyncMock(return_value="Success: Added task")}), \
                patch("core.security.security_manager.log_action"), patch("core.telemetry.record"), \
                patch.object(undo_mod, "DATA", self.dir), patch.object(undo_mod.undo, "store", self.dir / "u.json"):
            out = await reg._run_one("TODO", "add|milk", quiet=True)       # says success, but saved nothing
        self.assertIn("System Error", out)
        self.assertIn("did not work", out)

    async def test_runaway_reply_is_capped(self):
        from core.tool_registry import MAX_CALLS_PER_REPLY, ToolRegistry
        reg, ran = ToolRegistry(), []

        async def run(tag, content, quiet=False):
            ran.append(content)
            return "[ok]"
        reg._run_one = run
        await reg.process_response("<NEWS>a</NEWS>" * 30 + "<NEWS>b</NEWS>")
        self.assertEqual(ran, ["a", "b"])
        ran.clear()
        text, _ = await reg.process_response("".join(f"<NEWS>{i}</NEWS>" for i in range(30)))
        self.assertEqual(len(ran), MAX_CALLS_PER_REPLY)
        self.assertIn("Only the first", text)

    async def test_desktop_needs_a_fresh_look(self):
        from core import desktop_agent as d
        agent = d.DesktopAgent()
        agent._hwnd, agent._looked_in = 5, "earlier request"
        request_id.set("this request")
        with patch.object(agent, "_find", return_value=5), patch.object(agent, "_act") as act:
            self.assertIn("look", await agent.handle_command("keys|ctrl+b"))
            act.assert_not_called()

    def test_every_documented_tool_exists(self):
        from core.tool_catalog import TOOL_DOCS, select_tools
        from core.tool_registry import tool_registry
        self.assertFalse(set(TOOL_DOCS) - set(tool_registry.tools))
        self.assertIn("TRIGGER", select_tools("when a pdf lands in downloads summarise it"))
        self.assertIn("DESKTOP", select_tools("click the bold button in the excel window"))

    def test_policy(self):
        from core.approvals import NEVER_REMEMBER, policy
        self.assertTrue(policy("SANDBOX", "python|print(1)"))
        self.assertTrue(policy("LEARN", "run|x"))
        self.assertTrue(policy("PHONE", "file|c:/x"))
        self.assertIsNone(policy("PHONE", "send|hi"))
        self.assertIn("SKILL", NEVER_REMEMBER)


if __name__ == "__main__":
    unittest.main()
