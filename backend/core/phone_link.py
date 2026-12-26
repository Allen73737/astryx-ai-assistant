"""Phone link — use Astryx from your phone through your own private Telegram bot.

Set-up (Autopilot panel): make a bot with @BotFather, paste its token, then send the bot the 6-digit code shown.
From then on only that one chat is answered; everyone else is ignored.

From the phone: type or send a voice message (Malayalam too) and get the answer back; approve or deny risky actions
with buttons; /screen sends a screenshot, /status, /undo, /stop. While you're away from the PC, reminders and
finished jobs are forwarded. Admin mode can't be switched on from the phone.

  <PHONE>send|text</PHONE>   <PHONE>file|path</PHONE> (asks first)   <PHONE>screenshot</PHONE>

Everything sent this way passes through Telegram's servers. The token lives in Windows Credential Manager.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import secrets
import time
from pathlib import Path

import aiohttp
import structlog

from core.context import source

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "phone.json"
_SERVICE = "Astryx_Telegram"
AWAY_MIN = 2
CODE_LIFE_S = 600
MAX_FILE = 45 * 2**20
HELP = ("I'm connected to your PC. Type or send a voice message, in English or Malayalam.\n"
        "/screen – screenshot\n/status – how the PC is doing\n/undo – reverse the last change\n/stop – stop what I'm doing")


def clean(text: str) -> str:
    """A chat reply without tool calls, tool output or markdown marks."""
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL)
    text = re.sub(r"<([A-Z_]+)>.*?</\1>", "", text, flags=re.DOTALL)
    text = re.sub(r"\[System (?:Result|Error):.*?\](?=\s*\n\n|\s*$)", "", text, flags=re.DOTALL)
    text = re.sub(r"\*\*|__|^#{1,6}\s*", "", text, flags=re.MULTILINE)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def _screenshot() -> bytes:
    import pyautogui
    buf = io.BytesIO()
    pyautogui.screenshot().convert("RGB").save(buf, "JPEG", quality=80)
    return buf.getvalue()


def _decode_voice(data: bytes) -> bytes:
    """Telegram voice note (Opus) → 16 kHz mono 16-bit PCM."""
    import av
    out = bytearray()
    with av.open(io.BytesIO(data)) as box:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
        for frame in box.decode(audio=0):
            for r in resampler.resample(frame):
                out += bytes(r.planes[0])[:r.samples * 2]
    return bytes(out)


class PhoneLink:
    def __init__(self, store: Path = STORE) -> None:
        self.store = store
        try:
            self.conf: dict = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.conf = {}
        self._token = ""
        self._task: asyncio.Task | None = None
        self._session: aiohttp.ClientSession | None = None
        self._code, self._code_until, self._wrong = "", 0.0, 0
        self.error = ""

    # ─── Set-up ───────────────────────────────────────────────
    @property
    def paired(self) -> bool:
        return bool(self._token and self.conf.get("chat_id"))

    def _save(self) -> None:
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.conf), encoding="utf-8")
        os.replace(tmp, self.store)

    def status(self) -> dict:
        live = time.time() < self._code_until
        return {"connected": bool(self._token), "paired": self.paired, "bot": self.conf.get("bot", ""),
                "name": self.conf.get("name", ""), "code": self._code if live and not self.paired else "", "error": self.error}

    async def start(self) -> None:
        """At start-up: carry on with the saved bot."""
        try:
            import keyring
            self._token = await asyncio.to_thread(keyring.get_password, _SERVICE, "bot") or ""
        except Exception as e:
            logger.warning("phone_token_read_failed", error=type(e).__name__)
        if self._token:
            self._run()

    def _run(self) -> None:
        from api.websockets import ws_manager
        if self._on_event not in ws_manager.listeners:
            ws_manager.listeners.append(self._on_event)
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._poll())

    async def connect(self, token: str) -> str:
        token = token.strip()
        if not re.fullmatch(r"\d{6,}:[\w-]{30,}", token):
            return "That doesn't look like a bot token. BotFather gives one like 123456789:ABC…"
        await self._stop_polling()
        self._token = token
        me = await self._api("getMe")
        if not me:
            self._token = ""
            return "Telegram refused that token."
        import keyring
        keyring.set_password(_SERVICE, "bot", token)
        self.conf = {"bot": me["username"]}
        self._save()
        self.new_code()
        self._run()
        return f"Connected to @{me['username']}. Now open it in Telegram and send the code {self._code}."

    def new_code(self) -> None:
        self._code, self._code_until, self._wrong = f"{secrets.randbelow(10**6):06d}", time.time() + CODE_LIFE_S, 0

    async def _stop_polling(self) -> None:
        if self._task:
            self._task.cancel()
            self._task = None
        if self._session:
            await self._session.close()
            self._session = None

    async def disconnect(self) -> str:
        await self._stop_polling()
        self._token, self.conf = "", {}
        try:
            import keyring
            keyring.delete_password(_SERVICE, "bot")
        except Exception:
            pass
        self._save()
        return "Phone disconnected."

    # ─── Telegram ─────────────────────────────────────────────
    async def _api(self, method: str, timeout: float = 30, files: aiohttp.FormData | None = None, **params):
        """Result, or None. The token is part of the URL, so errors are logged by type only."""
        if not self._session or self._session.closed:
            self._session = aiohttp.ClientSession()
        try:
            async with self._session.post(f"https://api.telegram.org/bot{self._token}/{method}",
                                          **({"data": files} if files else {"json": params}),
                                          timeout=aiohttp.ClientTimeout(total=timeout)) as r:
                body = await r.json(content_type=None)
                if body.get("ok"):
                    return body["result"]
                self.error = str(body.get("description", ""))[:150]
                logger.warning("telegram_error", method=method, code=body.get("error_code"), why=self.error)
                if body.get("error_code") in (401, 409):
                    await asyncio.sleep(20)     # token revoked, or another program is reading the same bot
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
            logger.debug("telegram_unreachable", method=method, error=type(e).__name__)
        return None

    async def send(self, text: str, buttons: list | None = None) -> bool:
        if not self.paired or not text.strip():
            return False
        ok = True
        chunks = [text[i:i + 4000] for i in range(0, len(text), 4000)][:4]
        for i, chunk in enumerate(chunks):
            extra = {"reply_markup": {"inline_keyboard": [buttons]}} if buttons and i == len(chunks) - 1 else {}
            ok = bool(await self._api("sendMessage", chat_id=self.conf["chat_id"], text=chunk, **extra)) and ok
        return ok

    async def _send_file(self, method: str, field: str, data: bytes, name: str) -> bool:
        form = aiohttp.FormData()
        form.add_field("chat_id", str(self.conf["chat_id"]))
        form.add_field(field, data, filename=name)
        return bool(await self._api(method, timeout=120, files=form))

    async def _poll(self) -> None:
        offset, pause = 0, 1
        while True:
            started = time.monotonic()
            updates = await self._get_updates(offset)
            if updates is None:
                pause = min(pause * 2, 60) if time.monotonic() - started < 20 else 1
                await asyncio.sleep(pause)
                continue
            pause, self.error = 1, ""
            for u in updates:
                offset = u["update_id"] + 1
                try:
                    await self._update(u)
                except Exception as e:
                    logger.error("phone_update_failed", error=type(e).__name__)

    async def _get_updates(self, offset: int):
        form = aiohttp.FormData()
        for k, v in {"offset": offset, "timeout": 25, "allowed_updates": '["message","callback_query"]'}.items():
            form.add_field(k, str(v))
        return await self._api("getUpdates", timeout=40, files=form)

    async def _update(self, u: dict) -> None:
        if "callback_query" in u:
            q = u["callback_query"]
            if self.paired and q["from"]["id"] == self.conf["chat_id"]:
                verb, _, rid = q.get("data", "").partition(":")
                from core.approvals import approvals
                ok = verb in ("yes", "no") and approvals.resolve(rid, verb == "yes")
                await self._api("answerCallbackQuery", callback_query_id=q["id"],
                                text=("Approved" if verb == "yes" else "Denied") if ok else "That request has expired")
                if q.get("message"):
                    await self._api("editMessageReplyMarkup", chat_id=self.conf["chat_id"],
                                    message_id=q["message"]["message_id"], reply_markup={"inline_keyboard": []})
            return
        m = u.get("message") or {}
        chat = m.get("chat") or {}
        if chat.get("type") != "private" or m.get("from", {}).get("id") != chat.get("id"):
            return
        text = (m.get("text") or m.get("caption") or "").strip()
        if chat["id"] != self.conf.get("chat_id"):
            await self._pair(chat, text)
            return
        if time.time() - m.get("date", 0) > 900:
            return      # sent while the PC was off: running old orders later would surprise people
        if m.get("voice") or m.get("audio"):
            text = await self._voice(m.get("voice") or m["audio"])
            if not text:
                await self.send("I couldn't make out that voice message.")
                return
            await self.send(f"🎙 {text}")
        if text:
            await self._handle(text)

    async def _pair(self, chat: dict, text: str) -> None:
        if self.conf.get("chat_id") or not self._code or time.time() > self._code_until:
            return
        code = re.sub(r"\D", "", text)
        if secrets.compare_digest(code.encode(), self._code.encode()):
            self._code = ""
            self.conf |= {"chat_id": chat["id"], "name": chat.get("first_name", "")}
            self._save()
            await self.send("Paired. " + HELP)
            from api.websockets import ws_manager
            await ws_manager.broadcast_typed("autopilot_changed", {})
        elif code:
            self._wrong += 1
            if self._wrong >= 5:
                self._code = ""     # a new code has to be made at the PC

    async def _voice(self, info: dict) -> str:
        if info.get("file_size", 0) > 10 * 2**20:
            return ""
        f = await self._api("getFile", file_id=info["file_id"])
        if not f:
            return ""
        try:
            async with self._session.get(f"https://api.telegram.org/file/bot{self._token}/{f['file_path']}",
                                         timeout=aiohttp.ClientTimeout(total=60)) as r:
                pcm = await asyncio.to_thread(_decode_voice, await r.read())
        except Exception as e:
            logger.warning("phone_voice_failed", error=type(e).__name__)
            return ""
        from core.voice_engine import voice_engine
        return await voice_engine._transcribe_pcm(pcm, 16000)

    async def _handle(self, text: str) -> None:
        from core.orchestrator import orchestrator
        from core.screen_assist import screen_assist
        command = text.split()[0].lower().split("@")[0]
        if command in ("/start", "/help"):
            await self.send(HELP)
        elif command == "/screen":
            await self.screenshot()
        elif command == "/status":
            from core.sentinel import sentinel
            await self.send(clean(await sentinel.report()))
        elif command == "/undo":
            from core.undo import undo
            await self.send(await undo.undo_last())
        elif command == "/stop":
            await orchestrator.cancel_execution()
            await self.send("Stopped.")
        elif screen_assist.is_request(text):
            await self._look(text)
        else:
            await self._api("sendChatAction", chat_id=self.conf["chat_id"], action="typing")
            token = source.set("phone")     # the new task inherits this; replies find their way back by it
            asyncio.create_task(orchestrator.handle_message(text))
            source.reset(token)

    async def _look(self, question: str) -> None:
        import tempfile
        from core.screen_assist import screen_assist
        fd, path = tempfile.mkstemp(suffix=".jpg")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(await asyncio.to_thread(_screenshot))
            await self.send(await screen_assist.analyze(path, question))
        finally:
            os.remove(path)

    async def screenshot(self) -> bool:
        return await self._send_file("sendPhoto", "photo", await asyncio.to_thread(_screenshot), "screen.jpg")

    # ─── What the PC tells the phone ──────────────────────────
    async def _on_event(self, kind: str, payload: dict) -> None:
        if not self.paired:
            return
        from_phone = source.get() == "phone"
        if kind == "chat_response" and payload.get("done") and from_phone:
            await self.send(clean(payload.get("reply") or payload.get("content", "")) or "Done.")
            return
        if kind not in ("approval_request", "routine_fired"):
            return
        from core.activity_log import _idle_seconds
        if not from_phone and _idle_seconds() < AWAY_MIN * 60:
            return
        if kind == "approval_request":
            await self.send(f"⚠️ {payload['reason']}?\n\n{payload['detail'][:3000]}",
                            [{"text": "Approve", "callback_data": f"yes:{payload['id']}"},
                             {"text": "Deny", "callback_data": f"no:{payload['id']}"}])
        elif "approval" not in payload.get("title", ""):
            await self.send(f"🔔 {payload.get('title', '')}\n{payload.get('body', '')}")

    async def handle_command(self, data: str) -> str:
        if not self.paired:
            return "Error: no phone is connected. The user can set it up in the Autopilot panel (Phone)."
        action, _, arg = data.partition("|")
        action, arg = action.strip().lower(), arg.strip()
        if action == "send" and arg:
            return "Sent to the phone." if await self.send(arg) else f"Error: Telegram didn't accept it. {self.error}"
        if action == "screenshot":
            return "Screenshot sent to the phone." if await self.screenshot() else f"Error: couldn't send it. {self.error}"
        if action == "file" and arg:
            from core.undo import real_path
            path = real_path(arg)
            if not os.path.isfile(path):
                return f"Error: {path} not found."
            if os.path.getsize(path) > MAX_FILE:
                return "Error: Telegram bots can only send files up to 45 MB."
            data_ = await asyncio.to_thread(Path(path).read_bytes)
            return f"Sent {os.path.basename(path)} to the phone." \
                if await self._send_file("sendDocument", "document", data_, os.path.basename(path)) else f"Error: couldn't send it. {self.error}"
        return "PHONE actions: send|text, file|path, screenshot."


phone_link = PhoneLink()
