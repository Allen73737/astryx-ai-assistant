"""Long-term memory — what Astryx knows about its user, kept for months.

- Facts (identity, preferences, people, projects, goals, health, routines, dates) are extracted
  from conversations in the background, de-duplicated by meaning, and updated or deleted when the
  user says something that changes them ("I moved to Bangalore" replaces "lives in Kochi").
- Episodes: a one-line summary of each meaningful conversation ("On 08 Nov the user built…").
- Recall: the facts most relevant to the current message (semantic search with the local
  MiniLM embedding model) plus the user's core identity facts are added to every prompt.
- Explicit control: "remember that…", "forget…", "what do you remember about me".

Storage: data/long_term_memory.db (SQLite, embeddings stored alongside each fact).
"""

from __future__ import annotations

import asyncio
import json
import re
import sqlite3
import threading
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import structlog

from core.owner import owner

logger = structlog.get_logger(__name__)

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DB_PATH = DATA_DIR / "long_term_memory.db"
LEGACY_JSON = DATA_DIR / "memory.json"

CATEGORIES = ("identity", "preference", "relationship", "work", "goal", "health", "routine", "date",
              "episode", "other")
EXTRACT_EVERY_TURNS = 3       # user turns per background extraction pass
IDLE_FLUSH_S = 180            # extract leftover turns after this much quiet
DUPLICATE_SIM = 0.9           # cosine above this = same fact (newer wording wins)
RELEVANT_SIM = 0.22           # minimum similarity to be recalled (MiniLM scores related ideas ~0.25-0.5)

# "remember to buy milk" is a reminder (routines), not a fact — hence the (?!to\b)
_REMEMBER_RE = re.compile(
    r"^\s*(?:please\s+)?(?:remember|note|keep in mind|don'?t forget)\s+(?!to\b)(?:that\s+)?(.{4,})$", re.I)
_FORGET_RE = re.compile(r"^\s*(?:please\s+)?forget\s+(?:that\s+|about\s+)?(.{3,})$", re.I)
_RECALL_ALL_RE = re.compile(
    r"\b(what do you (remember|know) about me|what have you (learned|remembered) about me|"
    r"show (me )?(your|my) memor(y|ies))\b", re.I)


class LongTermMemory:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ef = None
        self._ef_failed = False
        self._pending: list[tuple[str, str]] = []
        self._last_turn_at = 0.0
        self._extracting = False
        self._init_db()

    # ─── Storage ──────────────────────────────────────────────
    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with self._lock, self._conn() as c:
            c.execute("""CREATE TABLE IF NOT EXISTS facts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                text TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'other',
                importance INTEGER NOT NULL DEFAULT 3,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                last_recalled TEXT,
                recall_count INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'auto',
                embedding BLOB)""")
            c.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
            migrated = c.execute("SELECT value FROM meta WHERE key='legacy_migrated'").fetchone()
        if not migrated:
            self._migrate_legacy()

    def _migrate_legacy(self) -> None:
        """One-time import of the old flat memory.json list."""
        items = []
        try:
            items = [str(x).strip() for x in json.loads(LEGACY_JSON.read_text(encoding="utf-8"))]
        except Exception:
            pass
        now = _now()
        with self._lock, self._conn() as c:
            for text in items:
                if len(text) >= 8:   # skip placeholders like "fact"
                    c.execute("INSERT INTO facts (text, category, importance, created_at, updated_at, source) "
                              "VALUES (?, 'other', 3, ?, ?, 'legacy')", (text, now, now))
            c.execute("INSERT OR REPLACE INTO meta VALUES ('legacy_migrated', ?)", (now,))

    def _rows(self, where: str = "", args: tuple = ()) -> list[dict]:
        with self._lock, self._conn() as c:
            rows = c.execute(f"SELECT * FROM facts {where}", args).fetchall()
        return [dict(r) for r in rows]

    # ─── Embeddings ───────────────────────────────────────────
    def _embedder(self):
        if self._ef is None and not self._ef_failed:
            try:
                from core.memory import memory_core
                self._ef = memory_core.ef
                if self._ef is None:
                    from chromadb.utils import embedding_functions
                    self._ef = embedding_functions.DefaultEmbeddingFunction()
            except Exception as e:
                logger.warning("ltm_embedder_unavailable", error=str(e))
                self._ef_failed = True
        return self._ef

    def _embed_sync(self, texts: list[str]) -> list[np.ndarray] | None:
        ef = self._embedder()
        if ef is None or not texts:
            return None
        try:
            vecs = [np.asarray(v, dtype=np.float32) for v in ef(texts)]
            return [v / (np.linalg.norm(v) or 1.0) for v in vecs]
        except Exception as e:
            logger.warning("ltm_embed_failed", error=str(e))
            return None

    async def _embed(self, texts: list[str]) -> list[np.ndarray] | None:
        return await asyncio.to_thread(self._embed_sync, texts)

    async def warm(self) -> None:
        """Load the embedding model and backfill missing vectors (called at startup)."""
        missing = self._rows("WHERE embedding IS NULL")
        if not missing:
            await self._embed(["warm up"])
            return
        vecs = await self._embed([r["text"] for r in missing])
        if vecs:
            with self._lock, self._conn() as c:
                for r, v in zip(missing, vecs):
                    c.execute("UPDATE facts SET embedding=? WHERE id=?", (v.tobytes(), r["id"]))

    @staticmethod
    def _vec(row: dict) -> np.ndarray | None:
        blob = row.get("embedding")
        return np.frombuffer(blob, dtype=np.float32) if blob else None

    def _scored(self, query_vec: np.ndarray | None, query: str, rows: list[dict]) -> list[tuple[float, dict]]:
        out = []
        q_words = set(re.findall(r"[a-z]{4,}", query.lower()))
        for r in rows:
            v = self._vec(r)
            if query_vec is not None and v is not None and v.shape == query_vec.shape:
                sim = float(np.dot(query_vec, v))
            else:   # no embedder: keyword overlap
                words = set(re.findall(r"[a-z]{4,}", r["text"].lower()))
                sim = len(q_words & words) / (len(q_words) or 1)
            out.append((sim, r))
        return sorted(out, key=lambda x: -x[0])

    # ─── Public API ───────────────────────────────────────────
    async def add(self, text: str, category: str = "other", importance: int = 3,
                  source: str = "auto") -> tuple[int, bool]:
        """Store a fact. Returns (id, created). A near-duplicate is updated instead."""
        text = re.sub(r"\s+", " ", text).strip().rstrip(".") + "."
        category = category if category in CATEGORIES else "other"
        importance = max(1, min(5, int(importance or 3)))
        vecs = await self._embed([text])
        vec = vecs[0] if vecs else None

        if vec is not None and category != "episode":
            for sim, row in self._scored(vec, text, self._rows("WHERE category != 'episode'"))[:1]:
                if sim >= DUPLICATE_SIM:
                    self._update_row(row["id"], text, vec, max(importance, row["importance"]))
                    return row["id"], False

        now = _now()
        with self._lock, self._conn() as c:
            cur = c.execute(
                "INSERT INTO facts (text, category, importance, created_at, updated_at, source, embedding) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (text, category, importance, now, now, source, vec.tobytes() if vec is not None else None))
            return cur.lastrowid, True

    def _update_row(self, fact_id: int, text: str, vec: np.ndarray | None, importance: int | None = None) -> None:
        with self._lock, self._conn() as c:
            c.execute("UPDATE facts SET text=?, embedding=?, updated_at=?, importance=COALESCE(?, importance) "
                      "WHERE id=?", (text, vec.tobytes() if vec is not None else None, _now(), importance, fact_id))

    async def update(self, fact_id: int, text: str) -> None:
        vecs = await self._embed([text])
        vec = vecs[0] if vecs else None
        if vec is not None:
            # The corrected fact may now say the same as another one — keep a single copy
            others = self._rows("WHERE id != ? AND category != 'episode'", (fact_id,))
            for sim, row in self._scored(vec, text, others)[:1]:
                if sim >= DUPLICATE_SIM:
                    self.delete(fact_id)
                    self._update_row(row["id"], text.strip(), vec)
                    return
        self._update_row(fact_id, text.strip(), vec)

    def delete(self, fact_id: int) -> bool:
        with self._lock, self._conn() as c:
            return c.execute("DELETE FROM facts WHERE id=?", (int(fact_id),)).rowcount > 0

    def delete_source(self, source: str) -> None:
        with self._lock, self._conn() as c:
            c.execute("DELETE FROM facts WHERE source=?", (source,))

    def list_facts(self, limit: int = 200) -> list[dict]:
        rows = self._rows("ORDER BY CASE category WHEN 'episode' THEN 1 ELSE 0 END, importance DESC, "
                          "updated_at DESC LIMIT ?", (limit,))
        return [{k: r[k] for k in ("id", "text", "category", "importance", "created_at", "updated_at",
                                   "recall_count", "source")} for r in rows]

    async def recall(self, query: str, k: int = 6) -> list[dict]:
        rows = self._rows()
        if not rows:
            return []
        vecs = await self._embed([query])
        scored = self._scored(vecs[0] if vecs else None, query, rows)
        now = datetime.now()
        picked: dict[int, dict] = {}
        for sim, r in scored:
            if len(picked) >= k or sim < RELEVANT_SIM:
                break
            age_days = (now - datetime.fromisoformat(r["updated_at"])).days
            if r["category"] == "episode" and age_days > 60 and sim < 0.5:
                continue   # old episodes only when clearly relevant
            picked[r["id"]] = r
        # Core identity is always in context ("who am I talking to")
        for r in sorted(rows, key=lambda r: -r["importance"]):
            if r["category"] == "identity" and r["importance"] >= 4 and r["id"] not in picked:
                picked[r["id"]] = r
            if len(picked) >= k + 4:
                break
        if picked:
            with self._lock, self._conn() as c:
                c.executemany("UPDATE facts SET last_recalled=?, recall_count=recall_count+1 WHERE id=?",
                              [(_now(), i) for i in picked])
        return list(picked.values())

    async def context_block(self, query: str) -> str:
        """Prompt section with what Astryx remembers that matters for this message."""
        try:
            facts = await asyncio.wait_for(self.recall(query), timeout=2.5)
        except Exception:
            return ""
        if not facts:
            return ""
        lines = []
        for f in facts:
            when = datetime.fromisoformat(f["updated_at"]).strftime("%d %b %Y")
            tag = "past conversation" if f["category"] == "episode" else f["category"]
            lines.append(f"- ({tag}, {when}) {f['text']}")
        return ("\n\nLONG-TERM MEMORY — things you know about the user from earlier conversations. Use them "
                "naturally when relevant (never recite the list, never say 'according to my memory'):\n"
                + "\n".join(lines))

    # ─── Learning from conversation ───────────────────────────
    def observe_turn(self, user_text: str, assistant_text: str) -> None:
        clean = re.sub(r"<([A-Z_]+)>.*?</\1>|\[System (?:Result|Error):.*?\]", "", assistant_text, flags=re.S)
        self._pending.append((user_text[:600], clean.strip()[:600]))
        self._last_turn_at = time.monotonic()
        if len(self._pending) >= EXTRACT_EVERY_TURNS:
            self.flush()

    def flush(self) -> None:
        if self._pending and not self._extracting:
            batch, self._pending = self._pending, []
            asyncio.create_task(self._extract(batch))

    def maybe_flush_idle(self) -> None:
        if self._pending and time.monotonic() - self._last_turn_at > IDLE_FLUSH_S:
            self.flush()

    async def _extract(self, turns: list[tuple[str, str]]) -> None:
        self._extracting = True
        try:
            user_text = " ".join(u for u, _ in turns)
            related = await self.recall(user_text, k=12)
            existing = "\n".join(f"[{f['id']}] ({f['category']}) {f['text']}" for f in related
                                 if f["category"] != "episode") or "(none)"
            convo = "\n".join(f"USER: {u}\nASSISTANT: {a}" for u, a in turns)
            prompt = (
                "You maintain the long-term memory of ASTRYX, a personal AI assistant, about its one user.\n"
                "From the conversation below, extract DURABLE facts about the user worth remembering for months: "
                "identity (name, city, job, studies, age), preferences and dislikes, relationships (people and who "
                "they are), projects and work, goals, health, routines, important dates.\n"
                "Do NOT store: one-off requests, small talk, general world knowledge, or anything only the "
                "assistant said. Write each fact as one short third-person sentence ('The user's sister is "
                "Anna.'). Importance 1-5 (5 = core identity).\n"
                "EXISTING MEMORIES (with ids) — if new information changes one, UPDATE it by id; DELETE ids that "
                "are now false; never add a duplicate.\n" + existing + "\n\n"
                "Also give a one-sentence 'episode' summary of what the user did or discussed, only if it is "
                "meaningful to recall later (else null).\n"
                f"Categories: {', '.join(c for c in CATEGORIES if c != 'episode')}.\n"
                'Reply with JSON only: {"add":[{"text":"","category":"","importance":3}],'
                '"update":[{"id":0,"text":""}],"delete":[0],"episode":null}\n\n'
                "CONVERSATION:\n" + convo
            )
            from core.local_llm_client import lm_client
            # gpt-oss spends tokens on hidden reasoning first: keep it low and leave room for the JSON
            raw = await lm_client.chat([{"role": "user", "content": prompt}], temperature=0.1, max_tokens=1500,
                                       reasoning_effort="low")
            m = re.search(r"\{.*\}", raw or "", re.S)
            if not m:
                return
            ops = json.loads(m.group(0))
            known = {f["id"] for f in related}
            # Updates/deletes first, so adds de-duplicate against the corrected memory
            for u in ops.get("update") or []:
                if isinstance(u, dict) and u.get("id") in known and u.get("text"):
                    await self.update(int(u["id"]), str(u["text"]))
            for d in ops.get("delete") or []:
                if d in known:
                    self.delete(int(d))
            added = 0
            for f in ops.get("add") or []:
                if isinstance(f, dict) and len(str(f.get("text", ""))) > 6:
                    _, created = await self.add(f["text"], f.get("category", "other"), f.get("importance", 3))
                    added += created
            episode = ops.get("episode")
            if isinstance(episode, str) and len(episode) > 12:
                await self.add(f"On {datetime.now():%d %b %Y}: {episode}", "episode", 2)
            logger.info("ltm_learned", added=added, updated=len(ops.get("update") or []),
                        deleted=len(ops.get("delete") or []), episode=bool(episode))
        except Exception as e:
            logger.warning("ltm_extract_failed", error=str(e))
        finally:
            self._extracting = False

    # ─── Explicit commands ────────────────────────────────────
    async def try_command(self, message: str) -> str | None:
        """Handle 'remember…', 'forget…', 'what do you remember about me'. None if not a memory command."""
        msg = message.strip()
        if _RECALL_ALL_RE.search(msg):
            return self.describe()
        m = _REMEMBER_RE.match(msg) if not msg.endswith("?") else None   # "remember the movie we saw?" is a question
        if m:
            fact = await self._third_person(m.group(1).strip().rstrip("."))
            fid, created = await self.add(fact, _guess_category(fact), 4, source="explicit")
            return (f"Noted, {owner.call}. I'll remember that." if created else "Got it — I've updated what I knew about that.")
        m = _FORGET_RE.match(msg)
        if m:
            target = m.group(1).strip()
            hits = await self.recall(target, k=1)
            if hits and await self._similar(target, hits[0]["text"]) >= 0.45:
                self.delete(hits[0]["id"])
                return f"Forgotten: \"{hits[0]['text']}\""
            return f"I don't have anything like that stored, {owner.call}."
        return None

    @staticmethod
    async def _third_person(fact: str) -> str:
        """'my sister is Anna' → 'The user's sister is Anna.' (LLM rewrite, plain fallback)."""
        try:
            from core.local_llm_client import lm_client
            out = await asyncio.wait_for(lm_client.chat([{"role": "user", "content": (
                "Rewrite this note about the user as one short third-person sentence starting with "
                "'The user', converting I/my/me to the user/the user's. Keep every detail, add nothing. "
                "Example: 'my sister is Anna' -> 'The user's sister is Anna.' Reply with the sentence only.\n\n" + fact)}],
                temperature=0, max_tokens=300, reasoning_effort="low"), timeout=6)
            out = (out or "").strip().strip('"')
            if 8 < len(out) < 400 and not out.startswith(("System Offline", "Error")):
                return out
        except Exception:
            pass
        return f"User said: {fact}"

    async def _similar(self, a: str, b: str) -> float:
        vecs = await self._embed([a, b])
        if not vecs:
            return 1.0 if a.lower() in b.lower() else 0.0
        return float(np.dot(vecs[0], vecs[1]))

    def describe(self, limit: int = 25) -> str:
        facts = [f for f in self.list_facts(limit * 2) if f["category"] != "episode"][:limit]
        if not facts:
            return f"I haven't stored anything about you yet, {owner.call}. Tell me things to remember, or just keep talking."
        by_cat: dict[str, list[str]] = {}
        for f in facts:
            by_cat.setdefault(f["category"], []).append(f["text"])
        return "### What I remember about you\n" + "\n".join(
            f"**{cat.title()}**\n" + "\n".join(f"- {t}" for t in items) for cat, items in by_cat.items())

    async def handle_tool(self, data: str) -> str:
        """<MEMORY>store|fact</MEMORY>, retrieve|query, forget|fact, list"""
        action, _, arg = (data or "list").partition("|")
        action = action.strip().lower()
        arg = arg.strip()
        if action in ("store", "add", "remember") and arg:
            _, created = await self.add(arg, _guess_category(arg), 4, source="explicit")
            return f"{'Stored' if created else 'Updated'} in long-term memory: {arg}"
        if action in ("retrieve", "recall", "search") and arg:
            facts = await self.recall(arg, k=8)
            return "\n".join(f"- {f['text']}" for f in facts) or "Nothing relevant remembered."
        if action == "forget" and arg:
            return await self.try_command(f"forget {arg}") or "Nothing to forget."
        return self.describe()


def _guess_category(text: str) -> str:
    t = text.lower()
    rules = [("relationship", r"\b(mother|father|mom|dad|sister|brother|wife|husband|friend|son|daughter|boss|girlfriend|boyfriend)\b"),
             ("preference", r"\b(like|love|prefer|hate|favou?rite|enjoy|don'?t like)\b"),
             ("health", r"\b(allerg|diet|medic|doctor|sleep|workout|gym)\w*"),
             ("date", r"\b(birthday|anniversary|exam|deadline)\b"),
             ("work", r"\b(work|job|project|company|office|college|university|study|studies)\b"),
             ("identity", r"\b(name is|years old|live[sd]? in|from)\b")]
    return next((cat for cat, rx in rules if re.search(rx, t)), "other")


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


long_term_memory = LongTermMemory()
