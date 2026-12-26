"""File index — search inside the user's own files, not just their names.

  <FILES>search|query</FILES>   "find the contract with the Kochi vendor", "my notes about the ML project"
  <FILES>reindex</FILES>        <FILES>status</FILES>

Indexes Documents, Desktop and Downloads (and OneDrive copies of them): names of every file, plus the text of
documents — txt/md/csv/code/html, PDF, Word (.docx) and PowerPoint (.pptx). Builds in the background at low
priority after startup and refreshes hourly, re-reading only files whose modification time changed.

Storage: data/file_index.db (SQLite full-text index). Local only.
"""

from __future__ import annotations

import asyncio
import os
import re
import sqlite3
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

DB = Path(__file__).resolve().parent.parent / "data" / "file_index.db"
_HOME = Path.home()
ROOTS = [_HOME / d for d in ("Documents", "Desktop", "Downloads")] + \
        [_HOME / "OneDrive" / d for d in ("Documents", "Desktop")]
TEXT_EXT = {".txt", ".md", ".csv", ".log", ".json", ".yaml", ".yml", ".ini", ".py", ".js", ".ts", ".tsx", ".jsx",
            ".java", ".c", ".cpp", ".h", ".cs", ".go", ".rs", ".html", ".htm", ".css", ".sql", ".xml", ".tex", ".rtf"}
DOC_EXT = {".pdf", ".docx", ".pptx"}
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".cache", "dist", "build", "out", ".next",
             "site-packages", "$recycle.bin", "appdata"}
MAX_FILE_BYTES = 25 * 2**20
MAX_TEXT = 20_000
REFRESH_S = 3600


def _read_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext in TEXT_EXT:
            if path.stat().st_size > 2 * 2**20:
                return ""
            raw = path.read_text(encoding="utf-8", errors="ignore")
            if ext in (".html", ".htm", ".xml"):
                raw = re.sub(r"<[^>]+>", " ", raw)
            return raw[:MAX_TEXT]
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            out = []
            for page in reader.pages[:30]:
                out.append(page.extract_text() or "")
                if sum(map(len, out)) > MAX_TEXT:
                    break
            return "\n".join(out)[:MAX_TEXT]
        if ext in (".docx", ".pptx"):
            with zipfile.ZipFile(path) as z:
                names = ["word/document.xml"] if ext == ".docx" else \
                    sorted(n for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n))
                xml = " ".join(z.read(n).decode("utf-8", "ignore") for n in names if n in z.namelist())
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", xml))[:MAX_TEXT]
    except Exception:
        return ""
    return ""


class FileIndex:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._task: asyncio.Task | None = None
        self.building = False
        self.last_built: float | None = None
        DB.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as con:
            con.execute("CREATE TABLE IF NOT EXISTS files (path TEXT PRIMARY KEY, name TEXT, mtime REAL, size INTEGER)")
            con.execute("CREATE VIRTUAL TABLE IF NOT EXISTS files_fts USING fts5(path UNINDEXED, name, body)")

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(DB, check_same_thread=False)

    # ─── Build ────────────────────────────────────────────────
    def start(self, delay_s: int = 120) -> None:
        if not self._task or self._task.done():
            self._task = asyncio.create_task(self._loop(delay_s))

    async def _loop(self, delay_s: int) -> None:
        await asyncio.sleep(delay_s)   # well after startup, when the user isn't waiting on anything
        while True:
            try:
                await asyncio.to_thread(self.build)
            except Exception as e:
                logger.error("file_index_build_failed", error=str(e))
            await asyncio.sleep(REFRESH_S)

    def build(self) -> dict:
        if self.building:
            return {"skipped": True}
        self.building = True
        started, added, seen = time.time(), 0, set()
        try:
            with self._lock, self._conn() as con:
                known = dict(con.execute("SELECT path, mtime FROM files").fetchall())
            for root in ROOTS:
                if not root.is_dir():
                    continue
                for dirpath, dirnames, filenames in os.walk(root):
                    dirnames[:] = [d for d in dirnames if d.lower() not in SKIP_DIRS and not d.startswith(".")]
                    batch = []
                    for fn in filenames:
                        p = Path(dirpath) / fn
                        try:
                            st = p.stat()
                        except OSError:
                            continue
                        key = str(p)
                        seen.add(key)
                        if known.get(key) == st.st_mtime or st.st_size > MAX_FILE_BYTES:
                            continue
                        ext = p.suffix.lower()
                        body = _read_text(p) if ext in TEXT_EXT or ext in DOC_EXT else ""
                        batch.append((key, fn, st.st_mtime, st.st_size, body))
                        time.sleep(0.002)   # stay a polite background citizen on a busy machine
                    if batch:
                        with self._lock, self._conn() as con:
                            for key, fn, mt, sz, body in batch:
                                con.execute("DELETE FROM files_fts WHERE path = ?", (key,))
                                con.execute("INSERT OR REPLACE INTO files VALUES (?, ?, ?, ?)", (key, fn, mt, sz))
                                con.execute("INSERT INTO files_fts (path, name, body) VALUES (?, ?, ?)",
                                            (key, re.sub(r"[_\-.]", " ", fn), body))
                        added += len(batch)
            gone = set(known) - seen
            if gone:
                with self._lock, self._conn() as con:
                    con.executemany("DELETE FROM files WHERE path = ?", [(g,) for g in gone])
                    con.executemany("DELETE FROM files_fts WHERE path = ?", [(g,) for g in gone])
            self.last_built = time.time()
            logger.info("file_index_built", updated=added, removed=len(gone), seconds=round(time.time() - started))
            return {"updated": added, "removed": len(gone)}
        finally:
            self.building = False

    # ─── Query ────────────────────────────────────────────────
    def search(self, query: str, limit: int = 10) -> list[dict]:
        words = re.findall(r"\w{2,}", query.lower())
        stop = {"the", "my", "a", "an", "of", "for", "with", "about", "find", "file", "files", "document", "where", "is"}
        terms = [w for w in words if w not in stop] or words
        if not terms:
            return []
        match = " ".join(f'"{t}"*' for t in terms)   # every term, prefix-matched
        with self._lock, self._conn() as con:
            rows = con.execute(
                "SELECT f.path, f.mtime, f.size, snippet(files_fts, 2, '«', '»', '…', 18) FROM files_fts "
                "JOIN files f ON f.path = files_fts.path WHERE files_fts MATCH ? "
                "ORDER BY bm25(files_fts, 0, 5.0, 1.0) LIMIT ?", (match, limit)).fetchall()
            if not rows and len(terms) > 1:   # loosen to any term
                rows = con.execute(
                    "SELECT f.path, f.mtime, f.size, snippet(files_fts, 2, '«', '»', '…', 18) FROM files_fts "
                    "JOIN files f ON f.path = files_fts.path WHERE files_fts MATCH ? "
                    "ORDER BY bm25(files_fts, 0, 5.0, 1.0) LIMIT ?",
                    (" OR ".join(f'"{t}"*' for t in terms), limit)).fetchall()
        return [{"path": p, "modified": mt, "size": sz, "snippet": sn} for p, mt, sz, sn in rows]

    def status(self) -> str:
        with self._lock, self._conn() as con:
            n = con.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        when = datetime.fromtimestamp(self.last_built).strftime("%d %b %H:%M") if self.last_built else "not yet this session"
        return f"File index: {n} files from {', '.join(r.name for r in ROOTS if r.is_dir())}. " \
               f"{'Building now. ' if self.building else ''}Last refreshed: {when}."

    async def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "status").split("|", 1)]
        action = parts[0].lower()
        if action == "reindex":
            if self.building:
                return "The file index is already being rebuilt."
            asyncio.create_task(asyncio.to_thread(self.build))
            return "Rebuilding the file index in the background."
        if action == "status":
            return self.status()
        query = parts[1] if action == "search" and len(parts) > 1 else data
        hits = await asyncio.to_thread(self.search, query)
        if not hits:
            extra = " The index is still being built — try again in a few minutes." if self.building or not self.last_built else ""
            return f"No files match “{query}”.{extra}"
        return f"Files matching “{query}”:\n" + "\n".join(
            f"- {h['path']} (modified {datetime.fromtimestamp(h['modified']):%d %b %Y})"
            + (f"\n  {h['snippet']}" if h["snippet"] else "") for h in hits)


file_index = FileIndex()
