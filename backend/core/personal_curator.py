"""Personal Curator — learns what the user cares about and curates a daily briefing.

- Interest profile: topics are extracted from the user's own messages (batched, in the background)
  and kept with decaying weights; explicitly followed topics are pinned.
- Daily briefing: weather, today's calendar, open to-dos, news picked for the user's top interests,
  followed stock tickers, and one suggestion — written up by the LLM in Astryx's voice.
- Morning hand-off: once the briefing time has passed, the first activation of the day greets the
  user with "your briefing is ready" instead of a bare "Yes, sir?".

Profile: data/personal_profile.json
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
from datetime import datetime
from pathlib import Path

import structlog

from core.owner import owner

logger = structlog.get_logger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
PROFILE_PATH = DATA_DIR / "personal_profile.json"

EXTRACT_EVERY = 8            # user messages per interest-extraction pass
DECAY = 0.93                 # learned interests fade unless they keep coming up
PINNED_WEIGHT = 100.0        # explicitly followed topics always rank first
NEWS_TIMEOUT_S = 8.0

# Commands and chit-chat that say nothing about the user's interests
_SKIP_RE = re.compile(
    r"^\s*(open|close|launch|start|stop|mute|unmute|play|pause|next|previous|volume|lock|shutdown|"
    r"hi|hello|hey|thanks|thank you|ok|okay|yes|no|good (morning|night|evening))\b", re.I)

_BRIEF_TRIGGERS = re.compile(
    r"\b(brief me|my briefing|daily briefing|morning briefing|what'?s my day( look like)?|"
    r"how does my day look|personal(ised|ized)? (news|feed|briefing))\b", re.I)

_DEFAULT_PROFILE = {
    "interests": {},          # topic -> weight (learned)
    "followed": [],           # explicitly followed topics
    "tickers": [],            # stock symbols to include
    "briefing_time": "08:00",
    "last_greeted_date": "",
    "last_briefing_date": "",
}


class PersonalCurator:
    def __init__(self) -> None:
        self.profile = self._load()
        self._pending: list[str] = []
        self._extracting = False
        self._task: asyncio.Task | None = None

    # ─── Profile persistence ─────────────────────────────────
    def _load(self) -> dict:
        try:
            data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
            return {**_DEFAULT_PROFILE, **data}
        except Exception:
            return json.loads(json.dumps(_DEFAULT_PROFILE))

    def _save(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = PROFILE_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.profile, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, PROFILE_PATH)
        except Exception as e:
            logger.warning("personal_profile_save_failed", error=str(e))

    # ─── Learning ─────────────────────────────────────────────
    def observe(self, message: str) -> None:
        """Queue a user message for interest learning (cheap; extraction runs in the background)."""
        text = (message or "").strip()
        if len(text) < 12 or _SKIP_RE.match(text) or text.startswith("<"):
            return
        self._pending.append(text[:300])
        if len(self._pending) >= EXTRACT_EVERY and not self._extracting:
            batch, self._pending = self._pending, []
            asyncio.create_task(self._extract(batch))

    async def _extract(self, batch: list[str]) -> None:
        self._extracting = True
        try:
            from core.local_llm_client import lm_client
            prompt = (
                "From these messages a user sent to their assistant, list up to 5 specific topics the user "
                "is genuinely interested in (e.g. 'Formula 1', 'React development', 'Kerala politics', "
                "'personal finance'). Ignore one-off commands. Reply with ONLY a JSON array of short strings.\n\n"
                + "\n".join(f"- {m}" for m in batch)
            )
            raw = await lm_client.chat([{"role": "user", "content": prompt}], temperature=0.2, max_tokens=800,
                                       reasoning_effort="low")
            m = re.search(r"\[.*?\]", raw or "", re.S)
            topics = [str(t).strip()[:40] for t in json.loads(m.group(0))] if m else []
        except Exception as e:
            logger.debug("interest_extraction_failed", error=str(e))
            topics = []
        finally:
            self._extracting = False

        if not topics:
            return
        interests = self.profile["interests"]
        for k in list(interests):
            interests[k] = round(interests[k] * DECAY, 3)
            if interests[k] < 0.3:
                del interests[k]
        for t in topics:
            if t:
                key = self._match_key(t) or t
                interests[key] = round(interests.get(key, 0) + 1.0, 3)
        self._save()
        logger.info("interests_learned", topics=topics)

    def _match_key(self, topic: str) -> str | None:
        low = topic.lower()
        return next((k for k in self.profile["interests"] if k.lower() == low), None)

    def top_interests(self, n: int = 4) -> list[str]:
        ranked = {t: PINNED_WEIGHT for t in self.profile["followed"]}
        for t, w in self.profile["interests"].items():
            if t.lower() not in (f.lower() for f in ranked):
                ranked[t] = w
        return [t for t, _ in sorted(ranked.items(), key=lambda kv: -kv[1])][:n]

    # ─── Explicit control ─────────────────────────────────────
    def follow(self, topic: str) -> str:
        topic = topic.strip()
        if not topic:
            return f"Tell me what to follow, {owner.call}."
        if topic.lower() not in (f.lower() for f in self.profile["followed"]):
            self.profile["followed"].append(topic)
            self._save()
        return f"Following {topic}. It will lead your briefings from now on."

    def unfollow(self, topic: str) -> str:
        low = topic.strip().lower()
        before = len(self.profile["followed"])
        self.profile["followed"] = [f for f in self.profile["followed"] if f.lower() != low]
        key = self._match_key(topic)
        if key:
            del self.profile["interests"][key]
        self._save()
        return f"Stopped following {topic}." if before != len(self.profile["followed"]) or key else \
            f"I wasn't tracking {topic}."

    def set_tickers(self, symbols: str) -> str:
        self.profile["tickers"] = [s.strip().upper() for s in re.split(r"[,\s]+", symbols) if s.strip()][:8]
        self._save()
        return f"Tracking {', '.join(self.profile['tickers']) or 'no tickers'} in your briefing."

    def set_briefing_time(self, hhmm: str) -> str:
        m = re.match(r"^\s*(\d{1,2})[:.]?(\d{2})?\s*(am|pm)?\s*$", hhmm, re.I)
        if not m:
            return "Use a time like 07:30 or 8am."
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3):
            h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
        if not (0 <= h < 24 and 0 <= mi < 60):
            return "That isn't a valid time."
        self.profile["briefing_time"] = f"{h:02d}:{mi:02d}"
        self._save()
        return f"Your briefing will be ready at {self.profile['briefing_time']} each day."

    def describe_profile(self) -> str:
        followed = ", ".join(self.profile["followed"]) or "none"
        learned = ", ".join(t for t in self.top_interests(8) if t not in self.profile["followed"]) or "still learning"
        tickers = ", ".join(self.profile["tickers"]) or "none"
        return (f"Followed topics: {followed}\nLearned interests: {learned}\n"
                f"Tickers: {tickers}\nBriefing time: {self.profile['briefing_time']}")

    # ─── Data gathering ───────────────────────────────────────
    @staticmethod
    def _todos(limit: int = 5) -> list[str]:
        path = DATA_DIR / "todo.db"
        if not path.exists():
            return []
        try:
            with sqlite3.connect(path) as conn:
                rows = conn.execute("SELECT task FROM todos WHERE status = 'Pending' ORDER BY id DESC LIMIT ?",
                                    (limit,)).fetchall()
            return [r[0] for r in rows]
        except Exception:
            return []

    @staticmethod
    def _calendar(limit: int = 5) -> list[str]:
        """Events mentioning today (by date or 'today'), else the most recently added ones."""
        path = DATA_DIR / "calendar.db"
        if not path.exists():
            return []
        try:
            with sqlite3.connect(path) as conn:
                rows = [r[0] for r in conn.execute("SELECT details FROM events ORDER BY id DESC LIMIT 40")]
        except Exception:
            return []
        now = datetime.now()
        marks = {"today", now.strftime("%Y-%m-%d"), now.strftime("%d/%m"), now.strftime("%d %b").lower(),
                 now.strftime("%B %d").lower(), now.strftime("%A").lower()}
        today = [r for r in rows if any(mk in r.lower() for mk in marks)]
        return (today or rows)[:limit]

    async def _agenda(self) -> list[str]:
        try:
            from core.calendar_hub import calendar_hub
            events = await asyncio.wait_for(calendar_hub.today(), timeout=15)
            if events:
                return [calendar_hub.fmt(e) for e in events]
        except Exception:
            pass
        return self._calendar()

    @staticmethod
    async def _mail() -> list[str]:
        try:
            from core.mail_client import mail_client
            if not mail_client.configured:
                return []
            mails = await mail_client.unread(8)
            return [f"{m['from']}: {m['subject']}" for m in mails]
        except Exception:
            return []

    @staticmethod
    async def _about_user() -> list[str]:
        try:
            from core.long_term_memory import long_term_memory
            facts = await long_term_memory.recall("my day plans goals work today", k=5)
            return [f["text"] for f in facts if f["category"] != "episode"]
        except Exception:
            return []

    @staticmethod
    async def _weather() -> str:
        try:
            from agents.automation import automation
            return await asyncio.wait_for(automation.get_weather(), timeout=10)
        except Exception:
            return ""

    @staticmethod
    async def _news_for(topic: str, per_topic: int = 2) -> list[dict]:
        try:
            from core.news_engine import fetch_rss_news
            items = await asyncio.wait_for(fetch_rss_news(topic, limit=6), timeout=NEWS_TIMEOUT_S)
        except Exception:
            return []
        seen, out = set(), []
        for it in items:
            key = it["title"].lower()[:60]
            if key not in seen:
                seen.add(key)
                out.append({"topic": topic, "title": it["title"], "source": it["source"],
                            "date": it.get("date", ""), "url": it.get("url", "")})
            if len(out) >= per_topic:
                break
        return out

    async def _stocks(self) -> list[str]:
        if not self.profile["tickers"]:
            return []

        def _fetch():
            import yfinance as yf
            lines = []
            for sym in self.profile["tickers"]:
                try:
                    info = yf.Ticker(sym).fast_info
                    price, prev = info.last_price, info.previous_close
                    if price and prev:
                        ch = (price - prev) / prev * 100
                        lines.append(f"{sym} {price:,.2f} ({ch:+.1f}%)")
                except Exception:
                    continue  # never report a made-up price
            return lines

        try:
            return await asyncio.wait_for(asyncio.to_thread(_fetch), timeout=12)
        except Exception:
            return []

    # ─── Briefing ─────────────────────────────────────────────
    async def build_briefing(self, spoken: bool = False) -> str:
        interests = self.top_interests(4)
        news_lists, weather, stocks = await asyncio.gather(
            asyncio.gather(*(self._news_for(t) for t in interests)),
            self._weather(),
            self._stocks(),
        )
        news = [n for lst in news_lists for n in lst]
        todos = self._todos()
        events, mail, about = await asyncio.gather(self._agenda(), self._mail(), self._about_user())
        now = datetime.now()

        facts = {
            "now": now.strftime("%A %d %B %Y, %I:%M %p"),
            "weather": weather,
            "calendar": events,
            "unread_email": mail,
            "about_the_user": about,
            "todos": todos,
            "interests": interests,
            "news": [f"[{n['topic']}] {n['title']} ({n['source']}, {n['date']})" for n in news],
            "stocks": stocks,
        }
        text = await self._compose(facts, spoken)
        self.profile["last_briefing_date"] = now.strftime("%Y-%m-%d")
        self._save()

        if not spoken and news:
            text += "\n\n#### Sources\n" + "\n".join(f"- [{n['title']}]({n['url']}) — {n['source']}"
                                                   for n in news if n["url"])
        return text

    async def _compose(self, facts: dict, spoken: bool) -> str:
        style = (
            "Speak it: 5-8 short natural sentences, no markdown, no lists, no URLs."
            if spoken else
            "Write it in markdown with short ### sections (only for sections that have data): "
            "Today, Your agenda, Inbox, Curated for you, Markets, Suggestion. Keep each item to one line."
        )
        prompt = (
            "You are ASTRYX, the user's personal assistant (address them as '" + owner.call + "'). Write their personal "
            f"briefing from these facts only — never invent events, prices or headlines. {style} "
            "In 'Curated for you', pick the most relevant headlines for their interests and say in a few words "
            "why each matters to them. Use 'about_the_user' to make it personal (never list those facts). "
            "End with one concrete suggestion for the day based on their agenda, email and to-dos.\n\nFACTS:\n" + json.dumps(facts, ensure_ascii=False, indent=1)
        )
        try:
            from core.local_llm_client import lm_client
            out = await lm_client.chat([{"role": "user", "content": prompt}], temperature=0.5,
                                       max_tokens=1200 if spoken else 1800, reasoning_effort="low")
            if out and not out.startswith(("System Offline", "Error:")):
                return out.strip()
        except Exception as e:
            logger.warning("briefing_compose_failed", error=str(e))
        return self._template(facts)

    @staticmethod
    def _template(f: dict) -> str:
        parts = [f"### Briefing — {f['now']}"]
        if f["weather"]:
            parts.append(f"**Weather:** {f['weather']}")
        if f["calendar"]:
            parts.append("### Your agenda\n" + "\n".join(f"- {e}" for e in f["calendar"]))
        if f["todos"]:
            parts.append("### Open to-dos\n" + "\n".join(f"- {t}" for t in f["todos"]))
        if f["news"]:
            parts.append("### Curated for you\n" + "\n".join(f"- {n}" for n in f["news"]))
        if f["stocks"]:
            parts.append("### Markets\n" + "\n".join(f"- {s}" for s in f["stocks"]))
        return "\n\n".join(parts)

    # ─── Hooks ────────────────────────────────────────────────
    @staticmethod
    def is_briefing_request(message: str) -> bool:
        # "every weekday at 8am give me my briefing" schedules one (ROUTINE) — don't brief right now
        if re.search(r"\b(every|each|weekdays?|weekends?|remind|schedule|tomorrow|at \d|set up)\b",
                     message or "", re.I):
            return False
        return bool(_BRIEF_TRIGGERS.search(message or ""))

    def activation_greeting(self, malayalam: bool = False) -> str | None:
        """First wake of the day after the briefing time → a time-aware greeting offering the briefing."""
        now = datetime.now()
        today = now.strftime("%Y-%m-%d")
        if self.profile["last_greeted_date"] == today or now.strftime("%H:%M") < self.profile["briefing_time"]:
            return None
        self.profile["last_greeted_date"] = today
        self._save()
        if self.profile["last_briefing_date"] == today:
            return None
        part = "morning" if now.hour < 12 else "afternoon" if now.hour < 17 else "evening"
        if malayalam:
            return "നമസ്കാരം. ഇന്നത്തെ ബ്രീഫിംഗ് തയ്യാറാണ് — 'brief me' എന്ന് പറഞ്ഞാൽ മതി."
        return f"Good {part}, {owner.call}. Your briefing is ready whenever you are — just say 'brief me'."

    async def handle_command(self, data: str) -> str:
        """<BRIEFING>today | interests | follow|topic | unfollow|topic | tickers|AAPL,TSLA | time|07:30</BRIEFING>"""
        parts = [p.strip() for p in (data or "today").split("|")]
        action, arg = parts[0].lower(), (parts[1] if len(parts) > 1 else "")
        if action in ("today", "brief", "now", ""):
            return await self.build_briefing()
        if action in ("interests", "profile"):
            return self.describe_profile()
        if action == "follow":
            return self.follow(arg)
        if action == "unfollow":
            return self.unfollow(arg)
        if action == "tickers":
            return self.set_tickers(arg)
        if action == "time":
            return self.set_briefing_time(arg)
        return "BRIEFING actions: today, interests, follow|topic, unfollow|topic, tickers|SYM,SYM, time|HH:MM"


personal_curator = PersonalCurator()
