"""Email — read and triage the inbox over IMAP, send over SMTP with explicit confirmation.

Reading never marks mail as read (BODY.PEEK). Sending is two-step and the second step is never
available to the LLM: a <MAIL>draft|…</MAIL> only stages a draft; it is sent when the *user*
says "send it" (orchestrator fast path) or presses Send in the UI.

Configure in backend/.env: JARVIS_EMAIL_ADDRESS, JARVIS_EMAIL_APP_PASSWORD (+ IMAP/SMTP hosts).
"""

from __future__ import annotations

import asyncio
import email
import html
import imaplib
import re
import smtplib
import ssl
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import parsedate_to_datetime, parseaddr

import structlog

from core.owner import owner

from config import settings

logger = structlog.get_logger(__name__)

SEND_CONFIRM_RE = re.compile(r"^\s*(yes,?\s*)?(send it|send the (e-?mail|mail|message|draft)|go ahead and send|confirm send)\b", re.I)
SEND_CANCEL_RE = re.compile(r"^\s*(cancel|discard|delete|don'?t send) (it|the (e-?mail|mail|draft))\b", re.I)
SETUP_HELP = ("Email isn't connected yet. Add JARVIS_EMAIL_ADDRESS and JARVIS_EMAIL_APP_PASSWORD to backend/.env "
              "(for Gmail create an App Password at myaccount.google.com/apppasswords), then restart Astryx.")


def _hdr(v) -> str:
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return str(v or "")


def _text_of(msg: email.message.Message, limit: int = 600) -> str:
    plain, rich = "", ""
    for part in msg.walk() if msg.is_multipart() else [msg]:
        if part.get_content_maintype() != "text" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if part.get_content_subtype() == "plain" and not plain:
            plain = text
        elif part.get_content_subtype() == "html" and not rich:
            rich = html.unescape(re.sub(r"<(script|style).*?</\1>|<[^>]+>", " ", text, flags=re.S | re.I))
    return re.sub(r"\s+", " ", plain or rich).strip()[:limit]


class MailClient:
    def __init__(self) -> None:
        self.pending_draft: dict | None = None

    @property
    def configured(self) -> bool:
        return bool(settings.EMAIL_ADDRESS and settings.EMAIL_APP_PASSWORD)

    # ─── Reading ──────────────────────────────────────────────
    def _fetch_sync(self, criteria: str, limit: int) -> list[dict]:
        box = imaplib.IMAP4_SSL(settings.EMAIL_IMAP_HOST, timeout=20)
        try:
            box.login(settings.EMAIL_ADDRESS, settings.EMAIL_APP_PASSWORD.replace(" ", ""))
            box.select("INBOX", readonly=True)
            typ, data = box.search(None, criteria)
            ids = (data[0].split() if typ == "OK" and data and data[0] else [])[-limit:]
            out = []
            for mid in reversed(ids):
                typ, msg_data = box.fetch(mid, "(BODY.PEEK[])")
                if typ != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                    continue
                msg = email.message_from_bytes(msg_data[0][1])
                name, addr = parseaddr(_hdr(msg.get("From")))
                try:
                    when = parsedate_to_datetime(msg.get("Date")).astimezone().strftime("%a %d %b %H:%M")
                except Exception:
                    when = ""
                out.append({"id": mid.decode(), "from": name or addr, "from_addr": addr,
                            "subject": _hdr(msg.get("Subject")) or "(no subject)", "date": when,
                            "snippet": _text_of(msg, 400)})
            return out
        finally:
            try:
                box.logout()
            except Exception:
                pass

    async def fetch(self, criteria: str = "UNSEEN", limit: int = 10) -> list[dict]:
        return await asyncio.wait_for(asyncio.to_thread(self._fetch_sync, criteria, limit), timeout=40)

    async def unread(self, limit: int = 10) -> list[dict]:
        return await self.fetch("UNSEEN", limit)

    async def search(self, query: str, limit: int = 8) -> list[dict]:
        q = query.replace('"', "")
        if "gmail" in settings.EMAIL_IMAP_HOST:
            return await self.fetch(f'X-GM-RAW "{q}"', limit)
        return await self.fetch(f'TEXT "{q}"', limit)

    async def triage(self, limit: int = 12) -> str:
        """Unread mail, most important first, with what needs a reply."""
        mails = await self.unread(limit)
        if not mails:
            return f"Inbox zero, {owner.call} — no unread email."
        listing = "\n".join(f"[{i + 1}] From: {m['from']} <{m['from_addr']}> | {m['date']} | {m['subject']}\n"
                            f"    {m['snippet'][:300]}" for i, m in enumerate(mails))
        try:
            from core.local_llm_client import lm_client
            out = await lm_client.chat([{"role": "user", "content": (
                "Triage these unread emails for the user. Group as: Needs your reply, Important, FYI, "
                "Promotions/newsletters (just count these). One line each: sender — what it is — what to do. "
                "Use only what is written; never invent details. Markdown, short.\n\n" + listing)}],
                temperature=0.2, max_tokens=1500, reasoning_effort="low")
            if out and not out.startswith(("System Offline", "Error")):
                return f"**{len(mails)} unread**\n\n{out.strip()}"
        except Exception:
            pass
        return f"**{len(mails)} unread**\n" + "\n".join(f"- {m['from']}: {m['subject']}" for m in mails)

    # ─── Sending (two-step) ───────────────────────────────────
    def draft(self, to: str, subject: str, body: str) -> str:
        to = to.strip()
        if not re.fullmatch(r"[^@\s,]+@[^@\s,]+\.[a-z]{2,}", to, re.I):
            return (f"I need a full email address for '{to}' before I can draft this. "
                    "Ask the user for it (or check long-term memory).")
        self.pending_draft = {"to": to, "subject": subject.strip(), "body": body.strip()}
        return (f"DRAFT READY (not sent). To: {to} | Subject: {subject.strip()}\n\n{body.strip()}\n\n"
                "Tell the user to say 'send it' to send, or 'cancel the email'.")

    def _send_sync(self, d: dict) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = settings.EMAIL_ADDRESS, d["to"], d["subject"]
        msg.set_content(d["body"])
        with smtplib.SMTP_SSL(settings.EMAIL_SMTP_HOST, settings.EMAIL_SMTP_PORT,
                              context=ssl.create_default_context(), timeout=30) as s:
            s.login(settings.EMAIL_ADDRESS, settings.EMAIL_APP_PASSWORD.replace(" ", ""))
            s.send_message(msg)

    async def send_pending(self) -> str:
        """Only ever called from a direct user action — never from an LLM tool tag."""
        if not self.pending_draft:
            return f"There's no email draft waiting, {owner.call}."
        if not self.configured:
            return SETUP_HELP
        d = self.pending_draft
        try:
            await asyncio.to_thread(self._send_sync, d)
        except Exception as e:
            logger.error("mail_send_failed", error=str(e))
            return f"Sending failed: {e}. The draft is still saved."
        self.pending_draft = None
        logger.info("mail_sent", to=d["to"])
        return f"Sent to {d['to']}: “{d['subject']}”."

    def cancel_pending(self) -> str:
        had = self.pending_draft is not None
        self.pending_draft = None
        return "Draft discarded." if had else "There was no draft."

    async def handle_command(self, data: str) -> str:
        """<MAIL>unread | triage | search|query | draft|to|subject|body</MAIL>"""
        parts = [p.strip() for p in (data or "triage").split("|")]
        action = parts[0].lower()
        if action == "draft":
            if len(parts) < 4:
                return "Usage: draft|to@address|subject|body"
            return self.draft(parts[1], parts[2], "|".join(parts[3:]))
        if action in ("send", "confirm"):
            return "Sending needs the user's own confirmation — ask them to say 'send it'."
        if not self.configured:
            return SETUP_HELP
        try:
            if action == "search" and len(parts) > 1:
                mails = await self.search(parts[1])
                return "\n".join(f"- {m['date']} | {m['from']}: {m['subject']} — {m['snippet'][:160]}"
                                 for m in mails) or "No matching email."
            if action == "unread":
                mails = await self.unread(15)
                return "\n".join(f"- {m['from']}: {m['subject']}" for m in mails) or "No unread email."
            return await self.triage()
        except imaplib.IMAP4.error as e:
            return f"The mail server rejected the login ({e}). Check the app password in backend/.env."
        except Exception as e:
            return f"Couldn't reach the mailbox: {e}"


mail_client = MailClient()
