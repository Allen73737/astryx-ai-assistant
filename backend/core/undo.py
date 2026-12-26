"""Undo — "undo that" reverses what the last request changed.

  <UNDO>last</UNDO>   <UNDO>list</UNDO>   <UNDO>id</UNDO>

Before a tool runs, `prepare()` notes the state it is about to change; afterwards `commit()` compares and stores
how to put it back. Covered: files written, copied, moved, deleted, zipped or unzipped; reminders, triggers,
to-dos, notes, calendar, expenses, health logs, memories; brightness and mute. Not covered: anything already
sent, bought or typed into another program, and shell or Python code.

Nothing newer is overwritten: if something changed again since, that part is left alone and reported. Files that
undo removes go to the Recycle Bin. Journal: data/undo.json, file backups: data/undo/ (kept 7 days).
"""

from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path

import structlog

from core.context import request_id

logger = structlog.get_logger(__name__)

DATA = Path(__file__).resolve().parent.parent / "data"
MAX_BACKUP = 50 * 2**20
KEEP_S = 7 * 86400
KEEP_N = 200

_DBS = {"TODO": "todo.db", "NOTES": "notes.db", "FINANCE": "finance.db", "HEALTH": "health.db",
        "CALENDAR": "calendar.db", "MEMORY": "long_term_memory.db"}
UNDO_RE = re.compile(r"^\W*(?:hey |ok |please |astryx,? |can you |could you )*(?:undo|revert|reverse|take back|put back)"
                     r"(?: (?:that|it|this|the last (?:thing|action|change|one)|what you (?:just )?did|everything))?"
                     r"(?: please)?\W*$", re.IGNORECASE)


def real_path(path: str) -> str:
    return os.path.abspath(os.path.expandvars(os.path.expanduser(path.strip().strip('"'))))


# ── SQLite stores: compare all rows before and after ──
def _enc(v):
    return {"b64": base64.b64encode(v).decode()} if isinstance(v, bytes) else v


def _dec(v):
    return base64.b64decode(v["b64"]) if isinstance(v, dict) else v


def _rows(db: Path) -> dict[str, dict[str, list]]:
    if not db.exists():
        return {}
    con = sqlite3.connect(db, timeout=5)
    try:
        tables = [r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
        return {t: {str(r[0]): [_enc(v) for v in r[1:]] for r in con.execute(f'SELECT rowid, * FROM "{t}"')} for t in tables}
    finally:
        con.close()


def _diff(before: dict, after: dict) -> dict:
    """{key: [old, new]} for whatever is different; None stands for absent."""
    return {k: [before.get(k), after.get(k)] for k in {**before, **after} if before.get(k) != after.get(k)}


def _undo_rows(op: dict) -> int:
    """Put rows back; returns how many had changed since and were left alone."""
    skipped = 0
    con = sqlite3.connect(DATA / op["db"], timeout=5)
    try:
        for table, changes in op["tables"].items():
            cols = [r[1] for r in con.execute(f'PRAGMA table_info("{table}")')]
            for rowid, (old, new) in changes.items():
                row = con.execute(f'SELECT * FROM "{table}" WHERE rowid=?', (rowid,)).fetchone()
                if ([_enc(v) for v in row] if row else None) != new:
                    skipped += 1
                    continue
                if new is not None:
                    con.execute(f'DELETE FROM "{table}" WHERE rowid=?', (rowid,))
                if old is not None:
                    names = ", ".join(f'"{c}"' for c in cols)
                    con.execute(f'INSERT INTO "{table}" ({names}) VALUES ({", ".join("?" * len(cols))})', [_dec(v) for v in old])
        con.commit()
    finally:
        con.close()
    return skipped


# ── Lists kept as JSON by a running service ──
def _service(name: str):
    if name == "ROUTINE":
        from core.routines import routines
        return routines
    from core.triggers import triggers
    return triggers


def _items(name: str) -> dict[str, dict]:
    # next_run / counters move on their own and are not a change made by the user
    return {i["id"]: json.loads(json.dumps(i)) for i in _service(name).items}


# ── Recycle Bin ──
def _restore_from_bin(path: str) -> bool:
    import pythoncom
    import win32com.client
    pythoncom.CoInitialize()
    try:
        shell = win32com.client.Dispatch("Shell.Application")
        folder, name = os.path.split(os.path.abspath(path))
        found = []
        for item in shell.NameSpace(10).Items():
            origin = item.ExtendedProperty("System.Recycle.DeletedFrom")
            # item.Name can hide the extension, so compare against both forms
            if origin and os.path.normcase(origin) == os.path.normcase(folder) and \
                    item.Name.lower() in (name.lower(), os.path.splitext(name)[0].lower()) and \
                    os.path.splitext(item.Path)[1].lower() == os.path.splitext(name)[1].lower():
                found.append((str(item.ExtendedProperty("System.Recycle.DateDeleted")), item))
        if not found or os.path.exists(path):
            return False
        item = max(found, key=lambda f: f[0])[1]
        os.makedirs(folder, exist_ok=True)
        binned, info = item.Path, os.path.join(os.path.dirname(item.Path), "$I" + os.path.basename(item.Path)[2:])
        shutil.move(binned, path)
        try:
            os.remove(info)      # the bin's own record of the file, now stale
        except OSError:
            pass
        return True
    finally:
        pythoncom.CoUninitialize()


def _sig(path: str) -> list | None:
    try:
        st = os.stat(path)
        return [st.st_size, st.st_mtime_ns] if os.path.isfile(path) else ["dir"]
    except OSError:
        return None


class Undo:
    def __init__(self, store: Path = DATA / "undo.json") -> None:
        self.store, self.backups = store, store.parent / "undo"
        try:
            self.entries: list[dict] = json.loads(store.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self.entries = []

    def _save(self) -> None:
        cutoff = time.time() - KEEP_S
        keep = [e for e in self.entries if e["at"] > cutoff][-KEEP_N:]
        kept_files = {op.get("backup") for e in keep for op in e["ops"]}
        self.entries = keep
        self.store.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.store.with_suffix(".tmp")
        tmp.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, self.store)
        if self.backups.exists():
            for f in self.backups.iterdir():
                if str(f) not in kept_files and f.stat().st_mtime < time.time() - 3600:
                    f.unlink(missing_ok=True)

    def _backup(self, path: str) -> str | None:
        if not os.path.isfile(path) or os.path.getsize(path) > MAX_BACKUP:
            return None
        self.backups.mkdir(parents=True, exist_ok=True)
        dst = self.backups / uuid.uuid4().hex
        shutil.copy2(path, dst)
        return str(dst)

    # ─── Recording ────────────────────────────────────────────
    def _will_write(self, path: str) -> dict:
        """State of a path that a tool is about to create or overwrite."""
        existed = os.path.exists(path)
        return {"path": path, "existed": existed, "backup": self._backup(path) if existed else None}

    def _prepare(self, tag: str, content: str) -> dict | None:
        parts = [p.strip() for p in content.split("|")]
        action = parts[0].lower()
        if tag in _DBS:
            return {"rows": _rows(DATA / _DBS[tag])}
        if tag in ("ROUTINE", "TRIGGER"):
            return {"items": _items(tag)}
        if tag == "FILE" and len(parts) > 1:
            return {"writes": [self._will_write(real_path(parts[0]))]}
        if tag != "FILEMANAGE" or len(parts) < 2:
            return None
        src = real_path(parts[1])
        dst = real_path(parts[2]) if len(parts) > 2 else ""
        if action == "delete":
            return {"deleted": src} if os.path.exists(src) else None
        if action in ("copy", "move") and dst:
            if os.path.isdir(dst) and not (action == "copy" and os.path.isdir(src)):
                dst = os.path.join(dst, os.path.basename(src))
            if action == "move":
                return {"moved": [src, dst]} if os.path.exists(src) and not os.path.exists(dst) else None
            return None if os.path.isdir(src) and os.path.exists(dst) else {"writes": [self._will_write(dst)]}
        if action == "zip" and dst:
            return {"writes": [self._will_write(dst)]}
        if action == "unzip" and dst:
            if not os.path.exists(dst):
                return {"writes": [self._will_write(dst)]}
            with zipfile.ZipFile(src) as z:
                names = [n for n in z.namelist() if not n.endswith("/")]
            return {"writes": [self._will_write(os.path.join(dst, n)) for n in names]} if len(names) <= 300 else None
        return None

    async def prepare(self, tag: str, content: str) -> dict | None:
        """State before a tool call; None when this call can't be undone."""
        try:
            if tag == "SYSTEM":
                action, _, target = content.partition("|")
                action = action.strip().lower()
                if action in ("mute", "unmute"):
                    return {"mute": True}
                if action == "brightness" and target.strip().isdigit():
                    from agents.automation import automation
                    level = re.search(r"(\d+)%", await automation.system_control("brightness", "status"))
                    return {"brightness": int(level.group(1))} if level else None
                return None
            return await asyncio.to_thread(self._prepare, tag, content)
        except Exception as e:
            logger.warning("undo_prepare_failed", tool=tag, error=str(e)[:150])
            return None

    def _ops(self, tag: str, before: dict) -> list[dict]:
        if "rows" in before:
            after = _rows(DATA / _DBS[tag])
            tables = {t: d for t in after if (d := _diff(before["rows"].get(t, {}), after[t]))}
            return [{"op": "rows", "db": _DBS[tag], "tables": tables}] if tables else []
        if "items" in before:
            changes = _diff(before["items"], _items(tag))
            return [{"op": "items", "service": tag, "changes": changes}] if changes else []
        if "writes" in before:
            ops = []
            for w in before["writes"]:
                sig = _sig(w["path"])
                if sig and (not w["existed"] or w["backup"]):
                    ops.append({"op": "write", "path": w["path"], "backup": w["backup"], "sig": sig})
            return ops
        if "moved" in before:
            src, dst = before["moved"]
            return [{"op": "move", "src": src, "dst": dst}] if os.path.exists(dst) and not os.path.exists(src) else []
        if "deleted" in before:
            return [] if os.path.exists(before["deleted"]) else [{"op": "bin", "path": before["deleted"]}]
        if "brightness" in before:
            return [{"op": "brightness", "level": before["brightness"]}]
        return [{"op": "mute"}] if "mute" in before else []

    async def commit(self, tag: str, content: str, before: dict | None) -> bool:
        """Store how to reverse the call. False if nothing actually changed."""
        if before is None:
            return False
        try:
            ops = await asyncio.to_thread(self._ops, tag, before)
        except Exception as e:
            logger.warning("undo_commit_failed", tool=tag, error=str(e)[:150])
            return False
        if not ops:
            return False
        what = content if tag != "FILE" else f"write {content.split('|', 1)[0]}"
        self.entries.append({"id": uuid.uuid4().hex[:6], "group": request_id.get() or uuid.uuid4().hex, "tag": tag,
                             "what": f"{tag.lower()}: {what[:90]}", "at": time.time(), "undone": False, "ops": ops})
        await asyncio.to_thread(self._save)
        return True

    # ─── Undoing ──────────────────────────────────────────────
    def _apply(self, op: dict) -> str:
        """Reverse one operation; '' on success, else why it was left alone."""
        kind = op["op"]
        if kind == "rows":
            n = _undo_rows(op)
            return f"{n} record(s) changed since" if n else ""
        if kind == "write":
            path = op["path"]
            now = _sig(path)
            if now is None and not op["backup"]:
                return ""
            if now is not None and now != op["sig"]:
                return f"{path} was edited since"
            if op["backup"]:
                shutil.copy2(op["backup"], path)
            else:
                import send2trash
                send2trash.send2trash(path)
            return ""
        if kind == "move":
            if not os.path.exists(op["dst"]) or os.path.exists(op["src"]):
                return f"{op['dst']} is no longer where I put it"
            os.makedirs(os.path.dirname(op["src"]), exist_ok=True)
            shutil.move(op["dst"], op["src"])
            return ""
        if kind == "bin":
            return "" if _restore_from_bin(op["path"]) else f"{op['path']} isn't in the Recycle Bin any more"
        return "unknown change"

    def _apply_items(self, op: dict) -> str:
        svc, skipped = _service(op["service"]), 0
        for iid, (old, new) in op["changes"].items():
            current = next((i for i in svc.items if i["id"] == iid), None)
            if (current is None) != (new is None):
                skipped += 1      # already gone (a reminder that fired), or added back
                continue
            if current is not None:
                svc.items.remove(current)
            if old is not None:
                svc.items.append(old)
        svc._save()
        return f"{skipped} item(s) changed since" if skipped else ""

    async def _undo_entries(self, entries: list[dict]) -> str:
        done, problems = [], []
        for e in entries:
            left = []
            for op in reversed(e["ops"]):
                try:
                    if op["op"] == "items":
                        why = self._apply_items(op)
                    elif op["op"] == "brightness":
                        from agents.automation import automation
                        await automation.system_control("brightness", str(op["level"]))
                        why = ""
                    elif op["op"] == "mute":
                        from agents.automation import automation
                        await automation.system_control("mute", "")
                        why = ""
                    else:
                        why = await asyncio.to_thread(self._apply, op)
                except Exception as err:
                    why = str(err)[:120]
                if why:
                    left.append(why)
            e["undone"] = True
            (problems if left else done).append(e["what"] + (f" ({'; '.join(left[:3])})" if left else ""))
        await asyncio.to_thread(self._save)
        out = ""
        if done:
            out = "Undone: " + "; ".join(done) + "."
        if problems:
            out += (" " if out else "") + "Couldn't fully undo: " + "; ".join(problems) + "."
        return out

    async def undo_last(self) -> str:
        open_ = [e for e in self.entries if not e["undone"]]
        if not open_:
            return "There's nothing I can undo. (I can reverse files, reminders, lists, notes and settings, but not messages sent or things done inside other apps.)"
        group = open_[-1]["group"]
        return await self._undo_entries([e for e in reversed(open_) if e["group"] == group])

    def listing(self) -> list[dict]:
        return [{k: e[k] for k in ("id", "what", "at", "undone")} for e in reversed(self.entries[-40:])]

    async def handle_command(self, data: str) -> str:
        arg = (data or "last").strip().lower()
        if arg == "list":
            rows = [e for e in self.listing() if not e["undone"]][:15]
            return "Can be undone (newest first):\n" + "\n".join(
                f"- [{e['id']}] {time.strftime('%a %H:%M', time.localtime(e['at']))} {e['what']}" for e in rows) if rows \
                else "Nothing to undo."
        if arg in ("", "last", "undo", "that"):
            return await self.undo_last()
        entry = next((e for e in self.entries if e["id"] == arg and not e["undone"]), None)
        return await self._undo_entries([entry]) if entry else f"No undoable change with id {arg}."


undo = Undo()
