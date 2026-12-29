"""Astryx Omega Hyper-Memory & Persistent Second Brain.

Combines:
  1. SQLite source-of-truth with categories, importance (1-10), pinned core identity facts,
     SHA-256 deduplication, timestamps, and access tracking.
  2. SQLite FTS5 BM25 keyword search (exact names, IDs, code tokens, acronyms).
  3. ChromaDB semantic vector embeddings (concept & paraphrase recall).
  4. Reciprocal Rank Fusion (RRF) + importance + recency + pinned boost.
  5. Persistent Knowledge Graph (NetworkX + SQLite) for entity-relation reasoning.
  6. Smart Knowledge Base Watchdog auto-indexer (.txt, .md, .py, .js, .ts, .tsx, .json, .csv, .pdf, .docx, .xlsx).
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import networkx as nx
import structlog
from watchdog.events import FileSystemEventHandler
from watchdog.observers import Observer

from config import KNOWLEDGE_FOLDER, MEMORY_DIR

logger = structlog.get_logger(__name__)

VALID_CATEGORIES = {
    "identity", "preference", "fact", "project", "person",
    "instruction", "event", "code", "knowledge", "note",
}
INDEXABLE_EXTENSIONS = {
    ".txt", ".md", ".py", ".js", ".ts", ".tsx", ".jsx",
    ".json", ".csv", ".yaml", ".yml", ".pdf", ".docx", ".xlsx",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _content_hash(text: str) -> str:
    norm = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _safe_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9_]{2,}", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"*' for t in tokens[:10])


def _extract_file_text(path: Path) -> str:
    ext = path.suffix.lower()
    try:
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(path))
            return "\n\n".join((p.extract_text() or "") for p in reader.pages[:80])
        if ext == ".docx":
            from docx import Document
            doc = Document(str(path))
            return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        if ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(str(path), data_only=True, read_only=True)
            parts = []
            for sheet in wb.sheetnames[:10]:
                ws = wb[sheet]
                rows = []
                for row in ws.iter_rows(max_row=200, values_only=True):
                    vals = [str(c) for c in row if c is not None]
                    if vals:
                        rows.append(" | ".join(vals))
                if rows:
                    parts.append(f"[Sheet: {sheet}]\n" + "\n".join(rows))
            wb.close()
            return "\n\n".join(parts)
        return path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        logger.warning("knowledge_extract_error", path=str(path), error=str(e))
        return ""


def _chunk_text(text: str, chunk_size: int = 1100, overlap: int = 160) -> list[str]:
    clean = text.strip()
    if not clean:
        return []
    if len(clean) <= chunk_size:
        return [clean]
    chunks: list[str] = []
    start = 0
    while start < len(clean):
        end = min(len(clean), start + chunk_size)
        if end < len(clean):
            split_at = max(clean.rfind("\n\n", start + 200, end), clean.rfind("\n", start + 200, end), clean.rfind(". ", start + 200, end))
            if split_at > start:
                end = split_at + 1
        chunk = clean[start:end].strip()
        if len(chunk) >= 30:
            chunks.append(chunk)
        if end >= len(clean):
            break
        start = max(end - overlap, start + 1)
    return chunks[:40]


class MemoryManager:
    """Thread-safe Hybrid Vector + FTS5 + Knowledge Graph Second Brain."""

    def __init__(self, memory_dir: Path = MEMORY_DIR, knowledge_dir: Path = KNOWLEDGE_FOLDER):
        self.memory_dir = Path(memory_dir)
        self.knowledge_dir = Path(knowledge_dir)
        self.memory_dir.mkdir(parents=True, exist_ok=True)
        self.knowledge_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self.db_path = self.memory_dir / "second_brain.db"
        self.legacy_graph_path = self.memory_dir / "graph.db"

        # 1. SQLite + FTS5 + Graph tables
        self._init_sqlite()
        self.graph = nx.DiGraph()
        self._load_graph_from_db()

        # 2. ChromaDB persistent vector store (initialized asynchronously so server boots in <3s!)
        self.chroma_client = None
        self.collection = None
        self._chroma_ready = False
        self._chroma_thread = threading.Thread(target=self._init_chroma_and_migrate, daemon=True, name="astryx-chroma-init")
        self._chroma_thread.start()

        # 3. Watchdog auto-indexer
        self.observer = None
        self._start_watchdog()

    def _init_chroma_and_migrate(self) -> None:
        self._init_chroma()
        self._migrate_legacy_data()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=15, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        return conn

    def _init_sqlite(self) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript("""
                    CREATE TABLE IF NOT EXISTS memories (
                        id TEXT PRIMARY KEY,
                        content TEXT NOT NULL,
                        content_hash TEXT NOT NULL,
                        category TEXT NOT NULL DEFAULT 'fact',
                        importance INTEGER NOT NULL DEFAULT 5,
                        pinned INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'user',
                        tags TEXT NOT NULL DEFAULT '[]',
                        access_count INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        last_accessed_at TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_memories_hash ON memories(content_hash);
                    CREATE INDEX IF NOT EXISTS idx_memories_pinned ON memories(pinned);
                    CREATE INDEX IF NOT EXISTS idx_memories_category ON memories(category);
                    CREATE INDEX IF NOT EXISTS idx_memories_source ON memories(source);

                    CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
                        id UNINDEXED,
                        content,
                        category,
                        tags,
                        source
                    );

                    CREATE TABLE IF NOT EXISTS graph_entities (
                        id TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        entity_type TEXT NOT NULL DEFAULT 'concept',
                        properties TEXT NOT NULL DEFAULT '{}',
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS graph_relations (
                        source TEXT NOT NULL,
                        target TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        weight REAL NOT NULL DEFAULT 1.0,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (source, target, relation)
                    );
                """)
                conn.commit()
            finally:
                conn.close()

    def _init_chroma(self) -> None:
        try:
            import chromadb
            client = chromadb.PersistentClient(path=str(self.memory_dir / "chromadb"))
            col = client.get_or_create_collection(
                name="astryx_omega_memory",
                metadata={"hnsw:space": "cosine"},
            )
            with self._lock:
                self.chroma_client = client
                self.collection = col
                self._chroma_ready = True
            logger.info("chromadb_initialized", count=col.count())
        except Exception as e:
            logger.warning("chromadb_unavailable_using_fts5_mode", error=str(e))
            with self._lock:
                self.chroma_client = None
                self.collection = None
                self._chroma_ready = True

    def _migrate_legacy_data(self) -> None:
        """One-time safe import from old 'astryx_memory' collection or 'graph.db' if present."""
        with self._lock:
            # Legacy Chroma collection
            if self.chroma_client:
                try:
                    existing_names = [c.name if hasattr(c, "name") else str(c) for c in self.chroma_client.list_collections()]
                    if "astryx_memory" in existing_names:
                        old_col = self.chroma_client.get_collection("astryx_memory")
                        data = old_col.get(include=["documents", "metadatas"])
                        docs = data.get("documents") or []
                        metas = data.get("metadatas") or []
                        for i, doc in enumerate(docs):
                            if doc and doc.strip():
                                meta = metas[i] if i < len(metas) and metas[i] else {}
                                self.add_memory(
                                    doc,
                                    category=meta.get("category", "knowledge" if meta.get("source") else "fact"),
                                    importance=int(meta.get("importance", 5)),
                                    source=str(meta.get("source", "legacy_migration")),
                                )
                except Exception as e:
                    logger.warning("legacy_chroma_migration_skipped", error=str(e))

            # Legacy graph.db
            if self.legacy_graph_path.exists():
                try:
                    old_conn = sqlite3.connect(str(self.legacy_graph_path))
                    old_conn.row_factory = sqlite3.Row
                    for row in old_conn.execute("SELECT id, type, properties FROM entities").fetchall():
                        props = {}
                        try:
                            props = json.loads(row["properties"] or "{}")
                        except Exception:
                            pass
                        self.add_entity(row["id"], row["type"] or "concept", props)
                    for row in old_conn.execute("SELECT source, target, relation FROM relationships").fetchall():
                        self.add_relation(row["source"], row["target"], row["relation"])
                    old_conn.close()
                except Exception:
                    pass

    def _load_graph_from_db(self) -> None:
        with self._lock:
            self.graph.clear()
            conn = self._connect()
            try:
                for row in conn.execute("SELECT * FROM graph_entities").fetchall():
                    props = {}
                    try:
                        props = json.loads(row["properties"] or "{}")
                    except Exception:
                        pass
                    self.graph.add_node(row["id"], name=row["name"], entity_type=row["entity_type"], **props)
                for row in conn.execute("SELECT * FROM graph_relations").fetchall():
                    self.graph.add_edge(row["source"], row["target"], relation=row["relation"], weight=row["weight"])
            finally:
                conn.close()

    def _start_watchdog(self) -> None:
        try:
            self.observer = Observer()
            self.observer.schedule(KnowledgeFolderHandler(self), path=str(self.knowledge_dir), recursive=True)
            self.observer.start()
        except Exception as e:
            logger.warning("watchdog_start_failed", error=str(e))
            self.observer = None

    # ═══════════════════════════════════════════════════════════════════
    #  MEMORY CRUD + DEDUPLICATION + VECTOR/FTS SYNC
    # ═══════════════════════════════════════════════════════════════════

    def _row_to_dict(self, row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
        d = dict(row)
        try:
            d["tags"] = json.loads(d["tags"]) if isinstance(d.get("tags"), str) else (d.get("tags") or [])
        except Exception:
            d["tags"] = []
        d["pinned"] = bool(d.get("pinned", 0))
        return d

    def add_memory(
        self,
        text: str,
        metadata: dict[str, Any] | None = None,
        *,
        category: str = "fact",
        importance: int = 5,
        pinned: bool = False,
        source: str = "user",
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Insert or intelligently deduplicate/upgrade a memory in SQLite + FTS5 + ChromaDB."""
        content = (text or "").strip()
        if not content:
            return {"status": "skipped", "reason": "empty"}

        meta = metadata or {}
        cat = str(meta.get("category", category)).lower()
        if cat not in VALID_CATEGORIES:
            cat = "fact"
        imp = max(1, min(10, int(meta.get("importance", importance))))
        pin = bool(meta.get("pinned", pinned))
        src = str(meta.get("source", source))
        tag_list = tags if tags is not None else (meta.get("tags") if isinstance(meta.get("tags"), list) else [])
        tag_str = json.dumps(list(dict.fromkeys(str(t).strip().lower() for t in tag_list if str(t).strip())))
        chash = _content_hash(content)
        now = _now_iso()

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM memories WHERE content_hash = ?", (chash,)).fetchone()
                if existing:
                    # Boost importance & pinned status instead of duplicating
                    new_imp = max(existing["importance"], imp)
                    new_pin = 1 if (existing["pinned"] or pin) else 0
                    conn.execute(
                        "UPDATE memories SET importance=?, pinned=?, updated_at=?, last_accessed_at=?, access_count=access_count+1 WHERE id=?",
                        (new_imp, new_pin, now, now, existing["id"]),
                    )
                    conn.commit()
                    rec = self._row_to_dict(conn.execute("SELECT * FROM memories WHERE id=?", (existing["id"],)).fetchone())
                    return {"status": "deduplicated", "memory": rec}

                mem_id = f"mem_{uuid.uuid4().hex[:12]}"
                conn.execute(
                    """INSERT INTO memories (id, content, content_hash, category, importance, pinned, source, tags, access_count, created_at, updated_at, last_accessed_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)""",
                    (mem_id, content, chash, cat, imp, 1 if pin else 0, src, tag_str, now, now, now),
                )
                conn.execute(
                    "INSERT INTO memories_fts (id, content, category, tags, source) VALUES (?, ?, ?, ?, ?)",
                    (mem_id, content, cat, tag_str, src),
                )
                conn.commit()
                rec = self._row_to_dict(conn.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone())
            finally:
                conn.close()

            if self.collection is not None:
                try:
                    self.collection.upsert(
                        ids=[mem_id],
                        documents=[content],
                        metadatas=[{"category": cat, "importance": imp, "pinned": pin, "source": src}],
                    )
                except Exception as e:
                    logger.warning("chroma_upsert_error", id=mem_id, error=str(e))

            return {"status": "created", "memory": rec}

    def update_memory(
        self,
        mem_id: str,
        *,
        content: str | None = None,
        category: str | None = None,
        importance: int | None = None,
        pinned: bool | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
                if not row:
                    return None
                new_content = content.strip() if content is not None else row["content"]
                new_cat = category.lower() if (category and category.lower() in VALID_CATEGORIES) else row["category"]
                new_imp = max(1, min(10, int(importance))) if importance is not None else row["importance"]
                new_pin = (1 if pinned else 0) if pinned is not None else row["pinned"]
                new_tags = json.dumps(tags) if tags is not None else row["tags"]
                new_hash = _content_hash(new_content)
                now = _now_iso()

                conn.execute(
                    """UPDATE memories SET content=?, content_hash=?, category=?, importance=?, pinned=?, tags=?, updated_at=?
                       WHERE id=?""",
                    (new_content, new_hash, new_cat, new_imp, new_pin, new_tags, now, mem_id),
                )
                conn.execute("DELETE FROM memories_fts WHERE id=?", (mem_id,))
                conn.execute(
                    "INSERT INTO memories_fts (id, content, category, tags, source) VALUES (?, ?, ?, ?, ?)",
                    (mem_id, new_content, new_cat, new_tags, row["source"]),
                )
                conn.commit()
                updated = self._row_to_dict(conn.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone())
            finally:
                conn.close()

            if self.collection is not None:
                try:
                    self.collection.upsert(
                        ids=[mem_id],
                        documents=[new_content],
                        metadatas=[{"category": new_cat, "importance": new_imp, "pinned": bool(new_pin), "source": updated["source"]}],
                    )
                except Exception as e:
                    logger.warning("chroma_update_error", id=mem_id, error=str(e))
            return updated

    def delete_memory(self, mem_id: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM memories WHERE id=?", (mem_id,))
                conn.execute("DELETE FROM memories_fts WHERE id=?", (mem_id,))
                conn.commit()
                deleted = cur.rowcount > 0
            finally:
                conn.close()

            if deleted and self.collection is not None:
                try:
                    self.collection.delete(ids=[mem_id])
                except Exception:
                    pass
            return deleted

    def delete_by_source(self, source: str) -> int:
        """Delete all indexed chunks belonging to a file source (used before re-indexing)."""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT id FROM memories WHERE source=?", (source,)).fetchall()
                ids = [r["id"] for r in rows]
                if not ids:
                    return 0
                conn.execute("DELETE FROM memories WHERE source=?", (source,))
                conn.execute("DELETE FROM memories_fts WHERE source=?", (source,))
                conn.commit()
            finally:
                conn.close()

            if self.collection is not None and ids:
                try:
                    self.collection.delete(ids=ids)
                except Exception:
                    pass
            return len(ids)

    def forget_matching(self, query: str) -> int:
        """Forget top semantically/keyword matching memories for a natural-language forget request."""
        matches = self.search_memory_detailed(query, n_results=3)
        count = 0
        for m in matches:
            if m.get("score", 0) >= 0.015:
                if self.delete_memory(m["id"]):
                    count += 1
        return count

    def list_memories(
        self,
        *,
        category: str | None = None,
        pinned_only: bool = False,
        query: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        if query and query.strip():
            return self.search_memory_detailed(query.strip(), n_results=limit, category=category)
        with self._lock:
            conn = self._connect()
            try:
                sql = "SELECT * FROM memories WHERE 1=1"
                params: list[Any] = []
                if category and category.lower() in VALID_CATEGORIES:
                    sql += " AND category=?"
                    params.append(category.lower())
                if pinned_only:
                    sql += " AND pinned=1"
                sql += " ORDER BY pinned DESC, importance DESC, updated_at DESC LIMIT ?"
                params.append(limit)
                rows = conn.execute(sql, params).fetchall()
                return [self._row_to_dict(r) for r in rows]
            finally:
                conn.close()

    def get_pinned_memories(self, limit: int = 25) -> list[dict[str, Any]]:
        return self.list_memories(pinned_only=True, limit=limit)

    # ═══════════════════════════════════════════════════════════════════
    #  HYBRID RRF SEARCH (ChromaDB Vector + SQLite FTS5 BM25 + Recency)
    # ═══════════════════════════════════════════════════════════════════

    def search_memory_detailed(
        self,
        query: str,
        n_results: int = 6,
        category: str | None = None,
    ) -> list[dict[str, Any]]:
        q = (query or "").strip()
        if not q:
            return self.list_memories(category=category, limit=n_results)

        scores: dict[str, float] = {}
        k = 40.0

        # 1. Semantic Vector Rank (ChromaDB)
        if self.collection is not None:
            try:
                total = self.collection.count()
                if total > 0:
                    fetch_n = min(max(n_results * 3, 12), total)
                    where = {"category": category.lower()} if (category and category.lower() in VALID_CATEGORIES) else None
                    res = self.collection.query(query_texts=[q], n_results=fetch_n, where=where)
                    ids = (res.get("ids") or [[]])[0]
                    dists = (res.get("distances") or [[]])[0]
                    for rank, mem_id in enumerate(ids):
                        dist = dists[rank] if rank < len(dists) else 1.0
                        if dist < 1.35:  # filter completely irrelevant vectors
                            scores[mem_id] = scores.get(mem_id, 0.0) + (1.25 / (k + rank + 1)) * max(0.2, 1.0 - dist * 0.4)
            except Exception as e:
                logger.warning("chroma_search_warning", error=str(e))

        # 2. Keyword BM25 Rank (SQLite FTS5)
        with self._lock:
            conn = self._connect()
            try:
                fts_q = _safe_fts_query(q)
                if fts_q:
                    try:
                        sql = "SELECT id, bm25(memories_fts) AS rank_score FROM memories_fts WHERE memories_fts MATCH ?"
                        params: list[Any] = [fts_q]
                        if category and category.lower() in VALID_CATEGORIES:
                            sql += " AND category=?"
                            params.append(category.lower())
                        sql += " ORDER BY rank_score LIMIT ?"
                        params.append(max(n_results * 3, 12))
                        rows = conn.execute(sql, params).fetchall()
                        for rank, row in enumerate(rows):
                            scores[row["id"]] = scores.get(row["id"], 0.0) + (1.0 / (k + rank + 1))
                    except Exception:
                        pass

                # Substring fallback if FTS/Chroma yielded little
                if len(scores) < n_results:
                    like = f"%{q[:60]}%"
                    rows = conn.execute(
                        "SELECT id FROM memories WHERE content LIKE ? ORDER BY pinned DESC, importance DESC LIMIT ?",
                        (like, n_results),
                    ).fetchall()
                    for rank, row in enumerate(rows):
                        scores[row["id"]] = scores.get(row["id"], 0.0) + (0.6 / (k + rank + 1))

                if not scores:
                    return []

                placeholders = ",".join("?" for _ in scores)
                rows = conn.execute(f"SELECT * FROM memories WHERE id IN ({placeholders})", list(scores.keys())).fetchall()
                now_ts = time.time()
                ranked: list[dict[str, Any]] = []
                for row in rows:
                    item = self._row_to_dict(row)
                    base = scores.get(item["id"], 0.0)
                    imp_mult = 0.75 + (item["importance"] / 10.0) * 0.55
                    pin_bonus = 0.008 if item["pinned"] else 0.0
                    try:
                        age_days = max(0.0, (now_ts - datetime.fromisoformat(item["updated_at"]).timestamp()) / 86400.0)
                    except Exception:
                        age_days = 30.0
                    recency_mult = 0.85 + 0.15 * math.exp(-age_days / 45.0)
                    item["score"] = round(base * imp_mult * recency_mult + pin_bonus, 5)
                    ranked.append(item)

                ranked.sort(key=lambda x: x["score"], reverse=True)
                top = ranked[:n_results]

                # Bump access count on recalled memories
                now = _now_iso()
                for item in top:
                    conn.execute(
                        "UPDATE memories SET access_count=access_count+1, last_accessed_at=? WHERE id=?",
                        (now, item["id"]),
                    )
                conn.commit()
                return top
            finally:
                conn.close()

    def search_memory(self, query: str, n_results: int = 5) -> list[str]:
        """Backward-compatible helper returning formatted memory strings."""
        return [
            f"[{m['category'].upper()}|imp:{m['importance']}|{'PIN' if m['pinned'] else m['id']}] {m['content']}"
            for m in self.search_memory_detailed(query, n_results=n_results)
        ]

    # ═══════════════════════════════════════════════════════════════════
    #  KNOWLEDGE GRAPH (NetworkX + SQLite Persistent)
    # ═══════════════════════════════════════════════════════════════════

    def _norm_id(self, name: str) -> str:
        return re.sub(r"[^a-z0-9_]+", "_", name.strip().lower()).strip("_") or "entity"

    def add_entity(self, name: str, entity_type: str = "concept", properties: dict[str, Any] | None = None) -> dict[str, Any]:
        eid = self._norm_id(name)
        props = properties or {}
        now = _now_iso()
        with self._lock:
            existing_props: dict[str, Any] = {}
            conn = self._connect()
            try:
                row = conn.execute("SELECT properties FROM graph_entities WHERE id=?", (eid,)).fetchone()
                if row:
                    try:
                        existing_props = json.loads(row["properties"] or "{}")
                    except Exception:
                        pass
                merged = {**existing_props, **props}
                conn.execute(
                    """INSERT INTO graph_entities (id, name, entity_type, properties, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(id) DO UPDATE SET name=excluded.name, entity_type=excluded.entity_type,
                       properties=excluded.properties, updated_at=excluded.updated_at""",
                    (eid, name.strip(), entity_type.strip().lower(), json.dumps(merged), now),
                )
                conn.commit()
            finally:
                conn.close()
            self.graph.add_node(eid, name=name.strip(), entity_type=entity_type.strip().lower(), **merged)
            return {"id": eid, "name": name.strip(), "type": entity_type.strip().lower(), "properties": merged}

    def add_relation(
        self,
        source: str,
        target: str,
        relation: str,
        source_type: str = "entity",
        target_type: str = "entity",
        weight: float = 1.0,
    ) -> dict[str, Any]:
        src_node = self.add_entity(source, source_type)
        tgt_node = self.add_entity(target, target_type)
        rel = re.sub(r"\s+", "_", relation.strip().lower())
        now = _now_iso()
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """INSERT INTO graph_relations (source, target, relation, weight, updated_at)
                       VALUES (?, ?, ?, ?, ?)
                       ON CONFLICT(source, target, relation) DO UPDATE SET weight=excluded.weight, updated_at=excluded.updated_at""",
                    (src_node["id"], tgt_node["id"], rel, float(weight), now),
                )
                conn.commit()
            finally:
                conn.close()
            self.graph.add_edge(src_node["id"], tgt_node["id"], relation=rel, weight=float(weight))
            return {"source": src_node["name"], "relation": rel, "target": tgt_node["name"]}

    def delete_entity(self, name_or_id: str) -> bool:
        eid = self._norm_id(name_or_id)
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM graph_entities WHERE id=?", (eid,))
                conn.execute("DELETE FROM graph_relations WHERE source=? OR target=?", (eid, eid))
                conn.commit()
                ok = cur.rowcount > 0
            finally:
                conn.close()
            if eid in self.graph:
                self.graph.remove_node(eid)
            return ok

    def query_graph(self, query: str, max_edges: int = 12) -> list[str]:
        """Find entity relationships connected to any term in the query."""
        q_low = (query or "").lower()
        tokens = [t for t in re.findall(r"[a-z0-9_]{2,}", q_low) if t not in {"the", "and", "for", "with", "that", "what", "who", "are", "you", "my", "is", "how"}]
        if not tokens and not q_low:
            return []

        results: list[str] = []
        with self._lock:
            matched_nodes = []
            for nid, data in self.graph.nodes(data=True):
                label = str(data.get("name", nid)).lower()
                if any(t in label or t in nid for t in tokens):
                    matched_nodes.append(nid)

            seen = set()
            for nid in matched_nodes:
                src_label = self.graph.nodes[nid].get("name", nid)
                for _, nbr, edata in self.graph.out_edges(nid, data=True):
                    nbr_label = self.graph.nodes[nbr].get("name", nbr)
                    line = f"{src_label} —[{edata.get('relation', 'related_to')}]→ {nbr_label}"
                    if line not in seen:
                        seen.add(line)
                        results.append(line)
                for nbr, _, edata in self.graph.in_edges(nid, data=True):
                    nbr_label = self.graph.nodes[nbr].get("name", nbr)
                    line = f"{nbr_label} —[{edata.get('relation', 'related_to')}]→ {src_label}"
                    if line not in seen:
                        seen.add(line)
                        results.append(line)
                if len(results) >= max_edges:
                    break
        return results[:max_edges]

    def get_graph_data(self, limit: int = 80) -> dict[str, Any]:
        with self._lock:
            nodes = []
            for nid, data in list(self.graph.nodes(data=True))[:limit]:
                nodes.append({
                    "id": nid,
                    "name": data.get("name", nid),
                    "type": data.get("entity_type", "concept"),
                    "degree": self.graph.degree(nid),
                })
            node_ids = {n["id"] for n in nodes}
            edges = []
            for s, t, data in self.graph.edges(data=True):
                if s in node_ids and t in node_ids:
                    edges.append({"source": s, "target": t, "relation": data.get("relation", "related_to")})
            return {"nodes": nodes, "edges": edges, "total_nodes": self.graph.number_of_nodes(), "total_edges": self.graph.number_of_edges()}

    # ═══════════════════════════════════════════════════════════════════
    #  AUTOMATIC PROMPT CONTEXT INJECTION
    # ═══════════════════════════════════════════════════════════════════

    def build_memory_context(self, query: str, n_recalled: int = 6) -> str:
        """Assemble core pinned identity + relevant hybrid memories + knowledge graph facts."""
        sections: list[str] = []

        pinned = self.get_pinned_memories(limit=20)
        if pinned:
            lines = [f"• [{m['category'].upper()}] {m['content']}" for m in pinned]
            sections.append("CORE PINNED MEMORIES (ALWAYS HONOR):\n" + "\n".join(lines))

        pinned_ids = {m["id"] for m in pinned}
        recalled = [m for m in self.search_memory_detailed(query, n_results=n_recalled + 4) if m["id"] not in pinned_ids][:n_recalled]
        if recalled:
            lines = [f"• [{m['category'].upper()} | {m['updated_at'][:10]}] {m['content']}" for m in recalled]
            sections.append("RELEVANT LONG-TERM MEMORIES:\n" + "\n".join(lines))

        graph_facts = self.query_graph(query, max_edges=8)
        if graph_facts:
            sections.append("KNOWLEDGE GRAPH CONNECTIONS:\n" + "\n".join(f"• {g}" for g in graph_facts))

        return "\n\n".join(sections)

    # ═══════════════════════════════════════════════════════════════════
    #  FILE & KNOWLEDGE BASE INDEXING
    # ═══════════════════════════════════════════════════════════════════

    def index_file(self, file_path: str | Path, category: str = "knowledge") -> int:
        p = Path(file_path)
        if not p.exists() or not p.is_file():
            return 0
        if p.suffix.lower() not in INDEXABLE_EXTENSIONS:
            return 0
        text = _extract_file_text(p)
        if not text.strip():
            return 0

        source_key = f"file:{p.resolve()}"
        self.delete_by_source(source_key)
        chunks = _chunk_text(text)
        added = 0
        for i, chunk in enumerate(chunks):
            tagged = f"[{p.name} — chunk {i + 1}/{len(chunks)}]\n{chunk}"
            res = self.add_memory(
                tagged,
                category=category,
                importance=5,
                source=source_key,
                tags=[p.suffix.lower().lstrip("."), p.stem.lower()],
            )
            if res.get("status") == "created":
                added += 1
        logger.info("knowledge_file_indexed", path=str(p), chunks=added)
        return added

    def index_folder(self, folder_path: str | Path, max_files: int = 80) -> dict[str, Any]:
        root = Path(folder_path)
        if not root.exists() or not root.is_dir():
            return {"files": 0, "chunks": 0, "error": f"Folder not found: {root}"}
        skip_dirs = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "out", "build"}
        files_indexed = 0
        chunks_added = 0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
            for fn in filenames:
                p = Path(dirpath) / fn
                if p.suffix.lower() in INDEXABLE_EXTENSIONS and p.stat().st_size < 5 * 1024 * 1024:
                    c = self.index_file(p)
                    if c > 0:
                        files_indexed += 1
                        chunks_added += c
                    if files_indexed >= max_files:
                        return {"files": files_indexed, "chunks": chunks_added, "capped": True}
        return {"files": files_indexed, "chunks": chunks_added}

    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
                pinned = conn.execute("SELECT COUNT(*) FROM memories WHERE pinned=1").fetchone()[0]
                cats = {
                    r["category"]: r["cnt"]
                    for r in conn.execute("SELECT category, COUNT(*) AS cnt FROM memories GROUP BY category").fetchall()
                }
            finally:
                conn.close()
            return {
                "total_memories": total,
                "pinned_memories": pinned,
                "categories": cats,
                "chroma_vectors": self.collection.count() if self.collection is not None else 0,
                "graph_entities": self.graph.number_of_nodes(),
                "graph_relations": self.graph.number_of_edges(),
                "knowledge_folder": str(self.knowledge_dir),
            }

    def export_all(self) -> dict[str, Any]:
        return {
            "exported_at": _now_iso(),
            "memories": self.list_memories(limit=5000),
            "graph": self.get_graph_data(limit=2000),
        }

    def stop(self) -> None:
        if self.observer:
            try:
                self.observer.stop()
                self.observer.join(timeout=3)
            except Exception:
                pass


class KnowledgeFolderHandler(FileSystemEventHandler):
    def __init__(self, mm: MemoryManager):
        self.mm = mm
        self._last_seen: dict[str, float] = {}

    def _should_process(self, path: str) -> bool:
        ext = Path(path).suffix.lower()
        if ext not in INDEXABLE_EXTENSIONS:
            return False
        now = time.time()
        if now - self._last_seen.get(path, 0) < 1.5:
            return False
        self._last_seen[path] = now
        return True

    def on_created(self, event):
        if not event.is_directory and self._should_process(event.src_path):
            self.mm.index_file(event.src_path)

    def on_modified(self, event):
        if not event.is_directory and self._should_process(event.src_path):
            self.mm.index_file(event.src_path)

    def on_deleted(self, event):
        if not event.is_directory:
            self.mm.delete_by_source(f"file:{Path(event.src_path).resolve()}")

    def on_moved(self, event):
        if not event.is_directory:
            self.mm.delete_by_source(f"file:{Path(event.src_path).resolve()}")
            if self._should_process(event.dest_path):
                self.mm.index_file(event.dest_path)


memory_manager = MemoryManager()
