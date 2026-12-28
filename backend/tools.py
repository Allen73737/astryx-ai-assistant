"""Astryx Omega Sovereign Tool Armory — 50+ Async-Safe Tools for Web, OS, Vision, Docs, Memory & Dev."""

from __future__ import annotations

import ast
import base64
import concurrent.futures
import fnmatch
import glob
import io
import json
import math
import operator
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import psutil
import pyperclip
import structlog
from bs4 import BeautifulSoup

try:
    import feedparser
except ImportError:
    feedparser = None

try:
    import pyautogui
    pyautogui.FAILSAFE = False
except Exception:
    pyautogui = None

try:
    from PIL import Image
except Exception:
    Image = None

try:
    from ddgs import DDGS
except ImportError:
    try:
        from duckduckgo_search import DDGS
    except ImportError:
        DDGS = None

try:
    import win32con
    import win32gui
    import win32process
except Exception:
    win32con = win32gui = win32process = None

try:
    from send2trash import send2trash
except Exception:
    send2trash = None

try:
    from rapidfuzz import fuzz
except Exception:
    fuzz = None

from config import SCREENSHOTS_DIR, settings_manager
from conversation_store import conversation_store
from memory_system import INDEXABLE_EXTENSIONS, memory_manager
from security import security_manager

logger = structlog.get_logger(__name__)

MAX_TOOL_OUTPUT_CHARS = 9000


def _truncate(text: str, limit: int = MAX_TOOL_OUTPUT_CHARS) -> str:
    if len(text) <= limit:
        return text
    head = int(limit * 0.72)
    tail = limit - head - 80
    return f"{text[:head]}\n\n... [truncated {len(text) - head - tail:,} chars] ...\n\n{text[-tail:]}"


def _resolve_path(path_str: str) -> Path:
    p = Path(os.path.expandvars(os.path.expanduser(path_str.strip())))
    return p if p.is_absolute() else (Path.cwd() / p).resolve()


def _safe_eval_expr(expr: str) -> Any:
    """Safe AST mathematical evaluator (no arbitrary builtins)."""
    ops = {
        ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
        ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
        ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos,
    }
    funcs = {
        name: getattr(math, name)
        for name in ("sqrt", "sin", "cos", "tan", "asin", "acos", "atan", "log", "log10", "log2", "exp", "floor", "ceil", "factorial", "degrees", "radians", "hypot")
    }
    funcs.update({"abs": abs, "round": round, "min": min, "max": max, "sum": sum})
    consts = {"pi": math.pi, "e": math.e, "tau": math.tau}

    def _eval(node):
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return node.value
        if isinstance(node, ast.Name) and node.id in consts:
            return consts[node.id]
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            left, right = _eval(node.left), _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 1000:
                raise ValueError("Exponent too large.")
            return ops[type(node.op)](left, right)
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](_eval(node.operand))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in funcs:
            args = [_eval(a) for a in node.args]
            return funcs[node.func.id](*args)
        if isinstance(node, (ast.Tuple, ast.List)):
            return [_eval(el) for el in node.elts]
        raise ValueError(f"Unsupported expression element: {ast.dump(node)}")

    tree = ast.parse(expr.replace("^", "**"), mode="eval")
    return _eval(tree)


def _image_to_data_url(path: Path, max_side: int = 1280, quality: int = 82) -> str:
    """Resize & compress image to JPEG data URL for fast Vision AI inference."""
    if Image is not None:
        with Image.open(path) as img:
            rgb = img.convert("RGB")
            rgb.thumbnail((max_side, max_side))
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode("ascii")


def _extract_youtube_id(url_or_id: str) -> str:
    s = url_or_id.strip()
    m = re.search(r"(?:v=|youtu\.be/|shorts/|embed/)([A-Za-z0-9_-]{11})", s)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", s):
        return s
    return s


def _discover_start_menu_app(target: str) -> str | None:
    """Fuzzy-match Windows Start Menu shortcuts so Astryx can open ANY installed app."""
    t_low = target.lower().strip()
    search_roots = [
        Path(os.environ.get("PROGRAMDATA", "C:/ProgramData")) / "Microsoft/Windows/Start Menu/Programs",
        Path(os.environ.get("APPDATA", "")) / "Microsoft/Windows/Start Menu/Programs",
    ]
    candidates: list[tuple[str, Path]] = []
    for root in search_roots:
        if not root.exists():
            continue
        for dirpath, _, filenames in os.walk(root):
            for fn in filenames:
                if fn.lower().endswith((".lnk", ".url")):
                    candidates.append((Path(fn).stem, Path(dirpath) / fn))
    if not candidates:
        return None
    for stem, path in candidates:
        if stem.lower() == t_low:
            return str(path)
    for stem, path in candidates:
        if t_low in stem.lower():
            return str(path)
    if fuzz is not None:
        best_score, best_path = 0, None
        for stem, path in candidates:
            score = fuzz.WRatio(t_low, stem.lower())
            if score > best_score:
                best_score, best_path = score, path
        if best_score >= 70 and best_path:
            return str(best_path)
    return None


def _get_pycaw_volume():
    from pycaw.pycaw import AudioUtilities
    speakers = AudioUtilities.GetSpeakers()
    return speakers.EndpointVolume


def _parse_trigger_time(when_str: str) -> str:
    """Accept ISO timestamps, 'HH:MM', or relative strings like 'in 15 minutes', 'in 2 hours'."""
    s = when_str.strip()
    low = s.lower()
    now = datetime.now()
    m = re.fullmatch(r"in\s+(\d+)\s*(s|sec|secs|second|seconds|m|min|mins|minute|minutes|h|hr|hrs|hour|hours|d|day|days)", low)
    if m:
        amt = int(m.group(1))
        unit = m.group(2)[0]
        delta = {"s": timedelta(seconds=amt), "m": timedelta(minutes=amt), "h": timedelta(hours=amt), "d": timedelta(days=amt)}[unit]
        return (now + delta).isoformat(timespec="seconds")
    m_hm = re.fullmatch(r"(\d{1,2}):(\d{2})(?:\s*(am|pm))?", low)
    if m_hm:
        hh, mm, ap = int(m_hm.group(1)), int(m_hm.group(2)), m_hm.group(3)
        if ap == "pm" and hh < 12:
            hh += 12
        if ap == "am" and hh == 12:
            hh = 0
        cand = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cand <= now:
            cand += timedelta(days=1)
        return cand.isoformat(timespec="seconds")
    # Validate ISO
    dt = datetime.fromisoformat(s.replace("Z", ""))
    return dt.isoformat(timespec="seconds")


def _schema(name: str, description: str, properties: dict[str, Any] | None = None, required: list[str] | None = None) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {
                "type": "object",
                "properties": properties or {},
                "required": required or [],
            },
        },
    }


class ToolRegistry:
    """50+ Sovereign tools covering Web, OS, Vision, Docs, Memory, Graph, Dev & Agenda."""

    def __init__(self):
        # Persistent Python namespace so variables survive across execute_python calls!
        self._py_namespace: dict[str, Any] = {
            "__builtins__": __builtins__,
            "os": os, "sys": sys, "json": json, "re": re, "math": math,
            "time": time, "datetime": datetime, "Path": Path,
            "psutil": psutil, "shutil": shutil, "glob": glob,
        }

        self.tools: dict[str, Any] = {
            # Web & Deep Research
            "search_web": self.search_web,
            "deep_research": self.deep_research,
            "read_webpage": self.read_webpage,
            "fetch_news": self.fetch_news,
            "get_weather": self.get_weather,
            "get_youtube_transcript": self.get_youtube_transcript,
            "open_url": self.open_url,
            "download_file": self.download_file,
            "http_request": self.http_request,
            # Memory & Knowledge Graph
            "add_memory": self.add_memory,
            "search_memory": self.search_memory,
            "update_memory": self.update_memory,
            "forget_memory": self.forget_memory,
            "list_memories": self.list_memories,
            "search_past_chats": self.search_past_chats,
            "graph_remember": self.graph_remember,
            "graph_query": self.graph_query,
            "index_folder": self.index_folder,
            # Execution & Coding
            "execute_command": self.execute_command,
            "execute_python": self.execute_python,
            "git_operation": self.git_operation,
            # Files & Office Documents
            "read_file": self.read_file,
            "write_file": self.write_file,
            "edit_file": self.edit_file,
            "move_file": self.move_file,
            "copy_file": self.copy_file,
            "delete_file": self.delete_file,
            "create_directory": self.create_directory,
            "search_files": self.search_files,
            "grep_files": self.grep_files,
            "list_directory": self.list_directory,
            # OS Telemetry, Processes & Windows
            "get_system_info": self.get_system_info,
            "list_processes": self.list_processes,
            "kill_process": self.kill_process,
            "list_windows": self.list_windows,
            "focus_window": self.focus_window,
            "window_action": self.window_action,
            # Hardware, Vision & Desktop Control
            "control_system": self.control_system,
            "take_screenshot": self.take_screenshot,
            "inspect_screen": self.inspect_screen,
            "inspect_image": self.inspect_image,
            "get_clipboard": self.get_clipboard,
            "set_clipboard": self.set_clipboard,
            "type_text": self.type_text,
            "click_screen": self.click_screen,
            "press_hotkey": self.press_hotkey,
            # Productivity, Math, Time & Secrets
            "create_task": self.create_task,
            "list_tasks": self.list_tasks,
            "complete_task": self.complete_task,
            "delete_task": self.delete_task,
            "create_reminder": self.create_reminder,
            "list_reminders": self.list_reminders,
            "delete_reminder": self.delete_reminder,
            "get_datetime": self.get_datetime,
            "calculate": self.calculate,
            "manage_secret": self.manage_secret,
        }

    def get_tool_schemas(self, subset: set[str] | None = None) -> list[dict[str, Any]]:
        all_schemas = [
            # Web & Research
            _schema("search_web", "Search the live internet (DuckDuckGo + Wikipedia) for facts, docs, code, products, or current events.", {
                "query": {"type": "string", "description": "Exact search query."},
                "max_results": {"type": "integer", "description": "Results count (default 6)."},
            }, ["query"]),
            _schema("deep_research", "Parallel multi-query deep research: runs several searches and scrapes top pages for thorough, cross-referenced intelligence.", {
                "topic": {"type": "string", "description": "Main research question or topic."},
                "subqueries": {"type": "array", "items": {"type": "string"}, "description": "Optional 2-4 focused search queries."},
                "scrape_top": {"type": "integer", "description": "How many top URLs to scrape (default 2, max 4)."},
            }, ["topic"]),
            _schema("read_webpage", "Fetch and extract clean readable text and key links from any webpage URL.", {
                "url": {"type": "string"},
                "offset": {"type": "integer", "description": "Character offset for pagination (default 0)."},
            }, ["url"]),
            _schema("fetch_news", "Fetch breaking real-time news headlines across any category/topic via Google News RSS.", {
                "category": {"type": "string", "description": "e.g. 'technology', 'AI', 'India', 'world', 'finance'."},
                "limit": {"type": "integer", "description": "Headline count (default 8)."},
            }),
            _schema("get_weather", "Get live weather conditions, temperature, humidity, wind, and 3-day forecast for any city.", {
                "location": {"type": "string", "description": "City name or 'current'."},
            }),
            _schema("get_youtube_transcript", "Extract the spoken transcript/captions from any YouTube video URL or video ID.", {
                "url_or_id": {"type": "string"},
                "language": {"type": "string", "description": "Preferred language code (default 'en')."},
            }, ["url_or_id"]),
            _schema("open_url", "Open a website URL in the user's default browser.", {"url": {"type": "string"}}, ["url"]),
            _schema("download_file", "Download a file from an HTTP/HTTPS URL to a local destination path.", {
                "url": {"type": "string"},
                "destination": {"type": "string", "description": "Local file path to save to."},
            }, ["url", "destination"]),
            _schema("http_request", "Send an HTTP API request (GET/POST/PUT/DELETE/PATCH) and return status and response body.", {
                "method": {"type": "string", "enum": ["GET", "POST", "PUT", "DELETE", "PATCH"]},
                "url": {"type": "string"},
                "headers": {"type": "object"},
                "json_body": {"type": "object"},
            }, ["method", "url"]),

            # Memory & Graph
            _schema("add_memory", "Store a permanent fact, preference, rule, identity detail, or note in Astryx's Hyper-Memory Second Brain.", {
                "text": {"type": "string", "description": "Clear, self-contained fact to remember forever."},
                "category": {"type": "string", "enum": ["identity", "preference", "fact", "project", "person", "instruction", "event", "code", "knowledge", "note"]},
                "importance": {"type": "integer", "description": "1 (minor) to 10 (critical)."},
                "pinned": {"type": "boolean", "description": "If true, injected into EVERY future prompt automatically."},
                "tags": {"type": "array", "items": {"type": "string"}},
            }, ["text"]),
            _schema("search_memory", "Hybrid semantic + keyword search across long-term Second Brain memories.", {
                "query": {"type": "string"},
                "category": {"type": "string"},
                "n_results": {"type": "integer"},
            }, ["query"]),
            _schema("update_memory", "Update an existing memory by its ID (e.g., mem_abc123).", {
                "mem_id": {"type": "string"},
                "content": {"type": "string"},
                "importance": {"type": "integer"},
                "pinned": {"type": "boolean"},
            }, ["mem_id"]),
            _schema("forget_memory", "Delete a memory by exact ID or by matching query text.", {
                "mem_id_or_query": {"type": "string"},
            }, ["mem_id_or_query"]),
            _schema("list_memories", "List stored long-term memories (optionally filtered by category or pinned status).", {
                "category": {"type": "string"},
                "pinned_only": {"type": "boolean"},
                "limit": {"type": "integer"},
            }),
            _schema("search_past_chats", "Search full-text across ALL previous conversations you have ever had with the user.", {
                "query": {"type": "string"},
                "limit": {"type": "integer"},
            }, ["query"]),
            _schema("graph_remember", "Add an entity-relationship triple to the persistent Knowledge Graph (e.g. Allen -> created -> Astryx).", {
                "source": {"type": "string"},
                "relation": {"type": "string"},
                "target": {"type": "string"},
                "source_type": {"type": "string"},
                "target_type": {"type": "string"},
            }, ["source", "relation", "target"]),
            _schema("graph_query", "Query connections and relationships in the Knowledge Graph for a person, project, or concept.", {
                "query": {"type": "string"},
            }, ["query"]),
            _schema("index_folder", "Ingest and semantically index all supported docs/code in a local folder into Astryx's Second Brain.", {
                "folder_path": {"type": "string"},
                "max_files": {"type": "integer"},
            }, ["folder_path"]),

            # Execution & Dev
            _schema("execute_command", "Execute any PowerShell/CMD command on Windows with full access and return stdout/stderr/exit code.", {
                "command": {"type": "string"},
                "cwd": {"type": "string", "description": "Optional working directory."},
                "timeout": {"type": "integer", "description": "Timeout seconds (default 60)."},
            }, ["command"]),
            _schema("execute_python", "Execute Python code in a persistent kernel session (variables stay alive between calls) and return output.", {
                "code": {"type": "string"},
                "reset_session": {"type": "boolean", "description": "Clear persistent variables first."},
            }, ["code"]),
            _schema("git_operation", "Run a git command in a repository directory (e.g. 'status', 'log -10 --oneline', 'diff --stat').", {
                "repo_path": {"type": "string"},
                "args": {"type": "string", "description": "Git subcommand and flags."},
            }, ["repo_path", "args"]),

            # Files & Documents
            _schema("read_file", "Read a file (supports plain text/code, PDF, Word .docx, Excel .xlsx, CSV, JSON) with optional line range.", {
                "path": {"type": "string"},
                "start_line": {"type": "integer"},
                "end_line": {"type": "integer"},
            }, ["path"]),
            _schema("write_file", "Create, overwrite, or append text to a file (automatically creates parent folders).", {
                "path": {"type": "string"},
                "content": {"type": "string"},
                "mode": {"type": "string", "enum": ["overwrite", "append"]},
            }, ["path", "content"]),
            _schema("edit_file", "Surgically replace an exact text snippet inside an existing file without rewriting the whole file.", {
                "path": {"type": "string"},
                "target": {"type": "string"},
                "replacement": {"type": "string"},
                "replace_all": {"type": "boolean"},
            }, ["path", "target", "replacement"]),
            _schema("move_file", "Move or rename a file or folder.", {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"]),
            _schema("copy_file", "Copy a file or folder.", {"source": {"type": "string"}, "destination": {"type": "string"}}, ["source", "destination"]),
            _schema("delete_file", "Delete a file or folder (moves safely to Windows Recycle Bin unless permanent=true).", {
                "path": {"type": "string"},
                "permanent": {"type": "boolean"},
            }, ["path"]),
            _schema("create_directory", "Create a directory (including nested parent directories).", {"path": {"type": "string"}}, ["path"]),
            _schema("search_files", "Find files recursively by glob pattern or fuzzy name match.", {
                "directory": {"type": "string"},
                "pattern": {"type": "string"},
                "limit": {"type": "integer"},
            }, ["directory", "pattern"]),
            _schema("grep_files", "Search inside files under a directory for text or regex pattern (ripgrep-style).", {
                "directory": {"type": "string"},
                "pattern": {"type": "string"},
                "glob_filter": {"type": "string", "description": "Optional filename filter like '*.py'."},
            }, ["directory", "pattern"]),
            _schema("list_directory", "List files and folders with sizes and modified timestamps.", {"path": {"type": "string"}}),

            # System, Processes & Windows
            _schema("get_system_info", "Detailed live PC telemetry: CPU %, per-core load, RAM, swap, all disks, battery, GPU, network I/O, IP, uptime."),
            _schema("list_processes", "List top running processes sorted by RAM or CPU.", {
                "sort_by": {"type": "string", "enum": ["memory", "cpu"]},
                "limit": {"type": "integer"},
                "filter_name": {"type": "string"},
            }),
            _schema("kill_process", "Terminate a process by PID or name.", {"name_or_pid": {"type": "string"}}, ["name_or_pid"]),
            _schema("list_windows", "List all currently visible desktop application windows with their PIDs and titles."),
            _schema("focus_window", "Bring a desktop window to the front by partial title match.", {"title": {"type": "string"}}, ["title"]),
            _schema("window_action", "Minimize, maximize, restore, or close a desktop window by title.", {
                "title": {"type": "string"},
                "action": {"type": "string", "enum": ["minimize", "maximize", "restore", "close"]},
            }, ["title", "action"]),

            # Hardware, Vision & Desktop
            _schema("control_system", "Control Windows volume (exact 0-100%), mute, brightness (exact 0-100%), open/close ANY app, lock PC, sleep, or empty recycle bin.", {
                "action": {"type": "string", "enum": [
                    "open_app", "close_app", "volume_set", "volume_get", "volume_mute", "volume_up", "volume_down",
                    "brightness_set", "brightness_get", "lock_screen", "sleep_pc", "empty_recycle_bin",
                ]},
                "target": {"type": "string", "description": "App name or numeric level (0-100) for volume_set/brightness_set."},
            }, ["action"]),
            _schema("take_screenshot", "Capture the user's primary display and save it as PNG.", {"filename": {"type": "string"}}),
            _schema("inspect_screen", "Capture the live screen and feed it to Astryx's Vision AI so you can SEE what is currently on the user's monitor!", {
                "question": {"type": "string", "description": "What to look for on screen."},
            }),
            _schema("inspect_image", "Load an image file from disk and pass it to Astryx's Vision AI for visual inspection.", {
                "path": {"type": "string"},
                "question": {"type": "string"},
            }, ["path"]),
            _schema("get_clipboard", "Read current text from the Windows clipboard."),
            _schema("set_clipboard", "Copy text to the Windows clipboard.", {"text": {"type": "string"}}, ["text"]),
            _schema("type_text", "Type text using keyboard simulation into the currently focused window.", {
                "text": {"type": "string"},
                "press_enter": {"type": "boolean"},
            }, ["text"]),
            _schema("click_screen", "Move mouse and click at screen coordinates (x, y).", {
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "button": {"type": "string", "enum": ["left", "right", "double"]},
            }, ["x", "y"]),
            _schema("press_hotkey", "Press keyboard shortcut combo (e.g. 'win,d', 'ctrl,shift,esc', 'alt,tab').", {"keys": {"type": "string"}}, ["keys"]),

            # Tasks, Reminders, Time, Math & Secrets
            _schema("create_task", "Create a persistent task/todo item.", {
                "title": {"type": "string"},
                "notes": {"type": "string"},
                "priority": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
                "due_at": {"type": "string"},
            }, ["title"]),
            _schema("list_tasks", "List saved tasks.", {"status": {"type": "string", "enum": ["open", "done", "all"]}}),
            _schema("complete_task", "Mark a task completed by ID or partial title.", {"task_id_or_title": {"type": "string"}}, ["task_id_or_title"]),
            _schema("delete_task", "Delete a task by ID.", {"task_id": {"type": "string"}}, ["task_id"]),
            _schema("create_reminder", "Set a real proactive timed reminder that fires a desktop/voice/HUD alert. Supports ISO time, 'HH:MM', or 'in 10 minutes' / 'in 2 hours'.", {
                "message": {"type": "string"},
                "when": {"type": "string", "description": "e.g. 'in 15 minutes', '18:30', or '2026-12-29T18:30:00'."},
                "repeat": {"type": "string", "enum": ["none", "hourly", "daily", "weekly"]},
            }, ["message", "when"]),
            _schema("list_reminders", "List upcoming reminders."),
            _schema("delete_reminder", "Delete a reminder by ID.", {"rem_id": {"type": "string"}}, ["rem_id"]),
            _schema("get_datetime", "Get exact current local date, time, weekday, and UTC offset."),
            _schema("calculate", "Evaluate mathematical expressions safely (trig, logs, powers, factorial, etc.).", {"expression": {"type": "string"}}, ["expression"]),
            _schema("manage_secret", "Store, retrieve, delete, or list keys in the Windows Credential Vault (never logs secret values).", {
                "action": {"type": "string", "enum": ["store", "get", "delete", "list"]},
                "service": {"type": "string"},
                "username": {"type": "string"},
                "value": {"type": "string"},
            }, ["action"]),
        ]
        if subset is None:
            return all_schemas
        return [s for s in all_schemas if s["function"]["name"] in subset]

    def execute_tool_rich(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Execute a tool and return structured dict: {text, images, duration_ms, status}."""
        args = {k: v for k, v in (args or {}).items() if v is not None}
        if name not in self.tools:
            return {"text": f"Error: Tool '{name}' not found.", "images": [], "duration_ms": 0, "status": "error"}

        t0 = time.perf_counter()
        images: list[str] = []
        status = "ok"
        try:
            logger.info("executing_tool", tool=name)
            raw = self.tools[name](**args)
            if isinstance(raw, dict) and "__vision_image__" in raw:
                text = raw["text"]
                images = [raw["__vision_image__"]]
            else:
                text = str(raw)
        except TypeError as te:
            status = "error"
            text = f"Argument error executing '{name}': {te}"
        except Exception as e:
            status = "error"
            text = f"Error executing '{name}': {e}"

        duration_ms = int((time.perf_counter() - t0) * 1000)
        text = _truncate(text)
        security_manager.log_action(name, args, text, duration_ms=duration_ms, status=status)
        return {"text": text, "images": images, "duration_ms": duration_ms, "status": status}

    def execute_tool(self, name: str, args: dict[str, Any] | None = None) -> str:
        return self.execute_tool_rich(name, args)["text"]

    # ═══════════════════════════════════════════════════════════════════
    #  1. WEB & DEEP RESEARCH
    # ═══════════════════════════════════════════════════════════════════

    def search_web(self, query: str, max_results: int = 6) -> str:
        results: list[str] = []
        max_r = max(1, min(15, int(max_results)))
        if DDGS:
            try:
                ddgs = DDGS(timeout=10)
                for item in list(ddgs.text(query, max_results=max_r)):
                    results.append(f"• **{item.get('title', '')}**\n  URL: {item.get('href', '')}\n  {item.get('body', '')}")
            except Exception as e:
                logger.warning("ddgs_search_warning", error=str(e))

        try:
            wiki_url = f"https://en.wikipedia.org/w/api.php?action=query&list=search&srsearch={urllib.parse.quote(query)}&format=json&utf8="
            req = urllib.request.Request(wiki_url, headers={"User-Agent": "Astryx-Omega/5.0"})
            with urllib.request.urlopen(req, timeout=6) as resp:
                pages = json.loads(resp.read().decode("utf-8", errors="ignore")).get("query", {}).get("search", [])[:2]
                for p in pages:
                    snip = BeautifulSoup(p.get("snippet", ""), "html.parser").get_text()
                    title = p.get("title", "")
                    link = f"https://en.wikipedia.org/wiki/{urllib.parse.quote(title.replace(' ', '_'))}"
                    results.append(f"• **Wikipedia: {title}**\n  URL: {link}\n  {snip}")
        except Exception as e:
            logger.warning("wiki_search_warning", error=str(e))

        return (f"### Online Search Results for: \"{query}\"\n\n" + "\n\n".join(results)) if results else f"No live search results found for '{query}'."

    def deep_research(self, topic: str, subqueries: list[str] | None = None, scrape_top: int = 2) -> str:
        queries = list(dict.fromkeys([topic] + (subqueries or [])[:4]))[:4]
        urls: list[str] = []
        sections: list[str] = [f"### Deep Research Dossier: {topic}\n"]

        def _run_search(q: str) -> tuple[str, list[dict[str, str]]]:
            items = []
            if DDGS:
                try:
                    items = list(DDGS(timeout=10).text(q, max_results=4))
                except Exception:
                    pass
            return q, items

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            for q, items in pool.map(_run_search, queries):
                if items:
                    sections.append(f"#### Query: {q}")
                    for it in items:
                        href = it.get("href", "")
                        if href and href not in urls:
                            urls.append(href)
                        sections.append(f"- **{it.get('title', '')}** ({href}): {it.get('body', '')}")

        n_scrape = max(0, min(4, int(scrape_top)))
        if urls and n_scrape > 0:
            to_scrape = urls[:n_scrape]
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(3, len(to_scrape))) as pool:
                scraped = list(pool.map(lambda u: (u, self.read_webpage(u, offset=0)), to_scrape))
            sections.append("\n#### Scraped Primary Sources")
            for u, content in scraped:
                sections.append(content[:2200])

        return "\n\n".join(sections)

    def read_webpage(self, url: str, offset: int = 0) -> str:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
        })
        with urllib.request.urlopen(req, timeout=14) as response:
            html = response.read().decode("utf-8", errors="ignore")
        soup = BeautifulSoup(html, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "form", "iframe"]):
            tag.extract()
        title = soup.title.string.strip() if soup.title and soup.title.string else url
        main = soup.find("article") or soup.find("main") or soup
        text = main.get_text(separator="\n", strip=True)
        lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) > 20]
        full = "\n\n".join(lines) if lines else text
        start = max(0, int(offset))
        chunk = full[start:start + 5500]
        more = f"\n\n[More available — call read_webpage with offset={start + 5500} (total {len(full)} chars)]" if start + 5500 < len(full) else ""
        return f"### Webpage: {title}\nURL: {url}\n\n{chunk}{more}"

    def fetch_news(self, category: str = "technology", limit: int = 8) -> str:
        lim = max(1, min(15, int(limit)))
        query = urllib.parse.quote(f"{category} news")
        url = f"https://news.google.com/rss/search?q={query}&hl=en-US&gl=US&ceid=US:en"
        if feedparser:
            feed = feedparser.parse(url)
            entries = feed.entries[:lim]
            if not entries:
                return f"No news found for '{category}'."
            lines = []
            for e in entries:
                src = getattr(getattr(e, "source", None), "title", "Google News")
                lines.append(f"• **{e.get('title', 'Untitled')}** ({src})\n  {e.get('published', '')}\n  {e.get('link', '')}")
            return f"### Live News: {category.title()}\n\n" + "\n\n".join(lines)
        return self.search_web(f"latest {category} news", max_results=lim)

    def get_weather(self, location: str = "") -> str:
        loc_q = urllib.parse.quote(location.strip()) if location and location.lower() != "current" else ""
        url = f"https://wttr.in/{loc_q}?format=j1"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Astryx-Omega/5.0"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            cur = data["current_condition"][0]
            area = data["nearest_area"][0]
            place = f"{area['areaName'][0]['value']}, {area['country'][0]['value']}"
            lines = [
                f"### Live Weather — {place}",
                f"• **Condition**: {cur['weatherDesc'][0]['value']}",
                f"• **Temp**: {cur['temp_C']}°C ({cur['temp_F']}°F) • Feels like {cur['FeelsLikeC']}°C",
                f"• **Humidity**: {cur['humidity']}% • **Wind**: {cur['windspeedKmph']} km/h {cur['winddir16Point']}",
                f"• **Visibility**: {cur['visibility']} km • **UV Index**: {cur['uvIndex']}",
                "\n**3-Day Forecast:**",
            ]
            for d in data.get("weather", [])[:3]:
                desc = d["hourly"][4]["weatherDesc"][0]["value"] if len(d.get("hourly", [])) > 4 else ""
                lines.append(f"• {d['date']}: {d['mintempC']}°C – {d['maxtempC']}°C • {desc}")
            return "\n".join(lines)
        except Exception:
            return self.search_web(f"current weather {location}", max_results=3)

    def get_youtube_transcript(self, url_or_id: str, language: str = "en") -> str:
        vid = _extract_youtube_id(url_or_id)
        try:
            from youtube_transcript_api import YouTubeTranscriptApi
            api = YouTubeTranscriptApi()
            langs = [language, "en", "en-US", "ml", "hi"]
            try:
                fetched = api.fetch(vid, languages=langs)
                text = " ".join(s.text for s in fetched)
            except Exception:
                # Fallback for older API signature
                data = YouTubeTranscriptApi.get_transcript(vid, languages=langs)
                text = " ".join(item["text"] for item in data)
            return f"### YouTube Transcript ({vid})\n\n{text[:8000]}"
        except Exception as e:
            return f"Failed to fetch transcript for '{vid}': {e}"

    def open_url(self, url: str) -> str:
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        webbrowser.open(url)
        return f"Opened {url} in default browser."

    def download_file(self, url: str, destination: str) -> str:
        dest = _resolve_path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as f:
            shutil.copyfileobj(resp, f)
        return f"Downloaded {dest.stat().st_size:,} bytes to {dest}"

    def http_request(self, method: str, url: str, headers: dict[str, Any] | None = None, json_body: dict[str, Any] | None = None) -> str:
        data = json.dumps(json_body).encode("utf-8") if json_body is not None else None
        hdrs = {"User-Agent": "Astryx-Omega/5.0"}
        if json_body is not None:
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update({str(k): str(v) for k, v in headers.items()})
        req = urllib.request.Request(url, data=data, headers=hdrs, method=method.upper())
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                return f"HTTP {resp.status}\n\n{body[:6000]}"
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", errors="replace")
            return f"HTTP {e.code} {e.reason}\n\n{body[:4000]}"

    # ═══════════════════════════════════════════════════════════════════
    #  2. MEMORY & KNOWLEDGE GRAPH
    # ═══════════════════════════════════════════════════════════════════

    def add_memory(self, text: str, category: str = "fact", importance: int = 7, pinned: bool = False, tags: list[str] | None = None) -> str:
        res = memory_manager.add_memory(text, category=category, importance=importance, pinned=pinned, source="assistant", tags=tags)
        mem = res.get("memory", {})
        return f"Memory {res['status']} (id={mem.get('id')}, category={mem.get('category')}, importance={mem.get('importance')}, pinned={mem.get('pinned')}): {mem.get('content')}"

    def search_memory(self, query: str, category: str | None = None, n_results: int = 8) -> str:
        results = memory_manager.search_memory_detailed(query, n_results=int(n_results), category=category)
        if not results:
            return "No matching long-term memories found."
        lines = [f"• [{m['id']} | {m['category'].upper()} | imp:{m['importance']}{' | PINNED' if m['pinned'] else ''}] {m['content']}" for m in results]
        return "### Long-Term Memory Matches\n" + "\n".join(lines)

    def update_memory(self, mem_id: str, content: str | None = None, importance: int | None = None, pinned: bool | None = None) -> str:
        updated = memory_manager.update_memory(mem_id, content=content, importance=importance, pinned=pinned)
        return f"Updated memory {mem_id}: {updated['content']}" if updated else f"Memory '{mem_id}' not found."

    def forget_memory(self, mem_id_or_query: str) -> str:
        if mem_id_or_query.startswith("mem_"):
            ok = memory_manager.delete_memory(mem_id_or_query)
            return f"Deleted memory {mem_id_or_query}." if ok else f"Memory {mem_id_or_query} not found."
        n = memory_manager.forget_matching(mem_id_or_query)
        return f"Removed {n} matching memor{'y' if n == 1 else 'ies'}."

    def list_memories(self, category: str | None = None, pinned_only: bool = False, limit: int = 25) -> str:
        items = memory_manager.list_memories(category=category, pinned_only=pinned_only, limit=int(limit))
        if not items:
            return "Second Brain has no matching memories yet."
        return "### Stored Memories\n" + "\n".join(
            f"• [{m['id']} | {m['category'].upper()} | imp:{m['importance']}{' | PIN' if m['pinned'] else ''}] {m['content']}"
            for m in items
        )

    def search_past_chats(self, query: str, limit: int = 8) -> str:
        hits = conversation_store.search_past_conversations(query, limit=int(limit))
        if not hits:
            return "No matching messages in past conversations."
        return "### Past Conversation Hits\n" + "\n".join(
            f"• [{h['created_at'][:16]} | {h['title']} | {h['role']}] {h['content'][:280]}"
            for h in hits
        )

    def graph_remember(self, source: str, relation: str, target: str, source_type: str = "entity", target_type: str = "entity") -> str:
        res = memory_manager.add_relation(source, target, relation, source_type=source_type, target_type=target_type)
        return f"Graph stored: {res['source']} —[{res['relation']}]→ {res['target']}"

    def graph_query(self, query: str) -> str:
        facts = memory_manager.query_graph(query, max_edges=20)
        return ("### Knowledge Graph Connections\n" + "\n".join(f"• {f}" for f in facts)) if facts else "No graph connections found for that query."

    def index_folder(self, folder_path: str, max_files: int = 60) -> str:
        res = memory_manager.index_folder(_resolve_path(folder_path), max_files=int(max_files))
        return json.dumps(res, indent=2)

    # ═══════════════════════════════════════════════════════════════════
    #  3. EXECUTION & DEV
    # ═══════════════════════════════════════════════════════════════════

    def execute_command(self, command: str, cwd: str | None = None, timeout: int = 60) -> str:
        work_dir = str(_resolve_path(cwd)) if cwd else None
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                capture_output=True, text=True, timeout=max(5, min(300, int(timeout))),
                cwd=work_dir, creationflags=flags,
            )
            parts = []
            if res.stdout.strip():
                parts.append(res.stdout.strip())
            if res.stderr.strip():
                parts.append(f"STDERR:\n{res.stderr.strip()}")
            if res.returncode != 0:
                parts.append(f"(Exit code: {res.returncode})")
            return "\n\n".join(parts) if parts else "Command completed cleanly with no output."
        except subprocess.TimeoutExpired:
            return f"Command timed out after {timeout}s."

    def execute_python(self, code: str, reset_session: bool = False) -> str:
        if reset_session:
            self._py_namespace = {
                "__builtins__": __builtins__,
                "os": os, "sys": sys, "json": json, "re": re, "math": math,
                "time": time, "datetime": datetime, "Path": Path,
                "psutil": psutil, "shutil": shutil, "glob": glob,
            }
        out_buf, err_buf = io.StringIO(), io.StringIO()
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout, sys.stderr = out_buf, err_buf
        try:
            # Try eval first for quick expressions
            try:
                compiled = compile(code, "<astryx>", "eval")
                val = eval(compiled, self._py_namespace)
                if val is not None:
                    print(repr(val))
            except SyntaxError:
                exec(compile(code, "<astryx>", "exec"), self._py_namespace)
            out, err = out_buf.getvalue().strip(), err_buf.getvalue().strip()
            res = "\n".join(p for p in [out, f"STDERR:\n{err}" if err else ""] if p)
            return res or "Python executed cleanly (no stdout)."
        except Exception as e:
            import traceback
            return f"Python Error: {e}\n{traceback.format_exc()[-1200:]}"
        finally:
            sys.stdout, sys.stderr = old_out, old_err

    def git_operation(self, repo_path: str, args: str) -> str:
        rp = _resolve_path(repo_path)
        if not rp.exists():
            return f"Repository path not found: {rp}"
        return self.execute_command(f"git {args}", cwd=str(rp), timeout=45)

    # ═══════════════════════════════════════════════════════════════════
    #  4. FILE SYSTEM & OFFICE DOCUMENTS
    # ═══════════════════════════════════════════════════════════════════

    def read_file(self, path: str, start_line: int | None = None, end_line: int | None = None) -> str:
        p = _resolve_path(path)
        if not p.exists():
            return f"Error: File not found: {p}"
        ext = p.suffix.lower()
        if ext == ".pdf":
            from pypdf import PdfReader
            reader = PdfReader(str(p))
            pages = [f"--- Page {i + 1} ---\n{(pg.extract_text() or '').strip()}" for i, pg in enumerate(reader.pages[:40])]
            return f"PDF: {p.name} ({len(reader.pages)} pages)\n\n" + "\n\n".join(pages)
        if ext == ".docx":
            from docx import Document
            doc = Document(str(p))
            paras = [pr.text for pr in doc.paragraphs if pr.text.strip()]
            return f"DOCX: {p.name}\n\n" + "\n".join(paras)
        if ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(str(p), data_only=True, read_only=True)
            out = []
            for s in wb.sheetnames[:8]:
                ws = wb[s]
                rows = [" | ".join(str(c) if c is not None else "" for c in r) for r in ws.iter_rows(max_row=120, values_only=True)]
                out.append(f"=== Sheet: {s} ===\n" + "\n".join(rows))
            wb.close()
            return "\n\n".join(out)

        text = p.read_text(encoding="utf-8", errors="replace")
        if start_line is not None or end_line is not None:
            lines = text.splitlines()
            s = max(1, int(start_line or 1)) - 1
            e = min(len(lines), int(end_line or len(lines)))
            return "\n".join(f"{idx + 1}: {ln}" for idx, ln in enumerate(lines[s:e], start=s))
        return text

    def write_file(self, path: str, content: str, mode: str = "overwrite") -> str:
        p = _resolve_path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a" if mode == "append" else "w", encoding="utf-8") as f:
            f.write(content)
        return f"Wrote {len(content):,} chars to '{p}' (mode={mode})."

    def edit_file(self, path: str, target: str, replacement: str, replace_all: bool = False) -> str:
        p = _resolve_path(path)
        if not p.exists():
            return f"Error: File not found: {p}"
        text = p.read_text(encoding="utf-8")
        count = text.count(target)
        if count == 0:
            return f"Error: Target snippet not found in '{p}'."
        new_text = text.replace(target, replacement) if replace_all else text.replace(target, replacement, 1)
        p.write_text(new_text, encoding="utf-8")
        return f"Edited '{p}': replaced {count if replace_all else 1} occurrence(s)."

    def move_file(self, source: str, destination: str) -> str:
        src, dst = _resolve_path(source), _resolve_path(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
        return f"Moved '{src}' → '{dst}'."

    def copy_file(self, source: str, destination: str) -> str:
        src, dst = _resolve_path(source), _resolve_path(destination)
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(str(src), str(dst), dirs_exist_ok=True)
        else:
            shutil.copy2(str(src), str(dst))
        return f"Copied '{src}' → '{dst}'."

    def delete_file(self, path: str, permanent: bool = False) -> str:
        p = _resolve_path(path)
        if not p.exists():
            return f"Error: Path not found: {p}"
        use_trash = (not permanent) and settings_manager.get("safe_delete", True) and send2trash is not None
        if use_trash:
            send2trash(str(p))
            return f"Safely moved '{p}' to Windows Recycle Bin."
        if p.is_dir():
            shutil.rmtree(str(p))
        else:
            p.unlink()
        return f"Permanently deleted '{p}'."

    def create_directory(self, path: str) -> str:
        p = _resolve_path(path)
        p.mkdir(parents=True, exist_ok=True)
        return f"Directory ready: {p}"

    def search_files(self, directory: str, pattern: str, limit: int = 60) -> str:
        root = _resolve_path(directory)
        if not root.exists():
            return f"Directory not found: {root}"
        skip = {".git", "node_modules", ".venv", "venv", "__pycache__"}
        exact: list[str] = []
        fuzzy_pool: list[tuple[int, str]] = []
        pat_low = pattern.lower().strip("*")
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for fn in filenames:
                full = os.path.join(dirpath, fn)
                if fnmatch.fnmatch(fn.lower(), pattern.lower()):
                    exact.append(full)
                    if len(exact) >= int(limit):
                        return f"Found {len(exact)}+ files:\n" + "\n".join(exact)
                elif fuzz and pat_low and len(exact) < 5:
                    sc = fuzz.partial_ratio(pat_low, fn.lower())
                    if sc >= 78:
                        fuzzy_pool.append((sc, full))
        if exact:
            return f"Found {len(exact)} files:\n" + "\n".join(exact)
        if fuzzy_pool:
            fuzzy_pool.sort(reverse=True)
            return "Fuzzy matches:\n" + "\n".join(p for _, p in fuzzy_pool[:20])
        return f"No files matching '{pattern}' found in '{root}'."

    def grep_files(self, directory: str, pattern: str, glob_filter: str = "*") -> str:
        root = _resolve_path(directory)
        if not root.exists():
            return f"Directory not found: {root}"
        rx = re.compile(pattern, re.IGNORECASE)
        skip = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "out"}
        hits: list[str] = []
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for fn in filenames:
                if not fnmatch.fnmatch(fn.lower(), glob_filter.lower()):
                    continue
                fp = Path(dirpath) / fn
                if fp.stat().st_size > 2 * 1024 * 1024 or fp.suffix.lower() not in (INDEXABLE_EXTENSIONS | {".html", ".css", ".bat", ".ps1", ".env", ".toml", ".xml", ".sql"}):
                    continue
                try:
                    for idx, line in enumerate(fp.read_text(encoding="utf-8", errors="ignore").splitlines(), start=1):
                        if rx.search(line):
                            hits.append(f"{fp}:{idx}: {line.strip()[:160]}")
                            if len(hits) >= 60:
                                return "Matches (capped at 60):\n" + "\n".join(hits)
                except Exception:
                    continue
        return ("Matches:\n" + "\n".join(hits)) if hits else f"No matches for '{pattern}' in '{root}'."

    def list_directory(self, path: str = ".") -> str:
        p = _resolve_path(path)
        if not p.exists():
            return f"Path not found: {p}"
        entries = sorted(p.iterdir(), key=lambda x: (not x.is_dir(), x.name.lower()))
        lines = []
        for item in entries[:120]:
            try:
                st = item.stat()
                kind = "<DIR>" if item.is_dir() else f"{st.st_size:>11,} B"
                mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                lines.append(f"{kind:<14} {mtime}  {item.name}")
            except Exception:
                lines.append(f"{'?':<14} {'':<16}  {item.name}")
        return f"Directory: {p} ({len(entries)} items)\n" + "\n".join(lines)

    # ═══════════════════════════════════════════════════════════════════
    #  5. OS TELEMETRY, PROCESSES & WINDOWS (FIXED via win32gui!)
    # ═══════════════════════════════════════════════════════════════════

    def get_telemetry_dict(self) -> dict[str, Any]:
        """Structured live telemetry dictionary for both tools and WebSocket HUD gauges."""
        cpu_total = psutil.cpu_percent(interval=0.15)
        cpu_per_core = psutil.cpu_percent(interval=0.0, percpu=True)
        mem = psutil.virtual_memory()
        swap = psutil.swap_memory()
        net = psutil.net_io_counters()
        disks = []
        for part in psutil.disk_partitions(all=False):
            try:
                u = psutil.disk_usage(part.mountpoint)
                disks.append({
                    "mount": part.mountpoint,
                    "used_gb": round(u.used / 1024**3, 1),
                    "total_gb": round(u.total / 1024**3, 1),
                    "percent": u.percent,
                })
            except Exception:
                continue
        batt = psutil.sensors_battery()
        try:
            ip = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip = "unknown"
        return {
            "hostname": socket.gethostname(),
            "ip": ip,
            "cpu_percent": cpu_total,
            "cpu_cores": psutil.cpu_count(logical=True),
            "cpu_per_core": cpu_per_core,
            "ram_percent": mem.percent,
            "ram_used_gb": round(mem.used / 1024**3, 2),
            "ram_total_gb": round(mem.total / 1024**3, 2),
            "swap_percent": swap.percent,
            "disks": disks,
            "battery": {"percent": round(batt.percent), "plugged": bool(batt.power_plugged)} if batt else None,
            "net_sent_mb": round(net.bytes_sent / 1024**2, 1),
            "net_recv_mb": round(net.bytes_recv / 1024**2, 1),
            "uptime_hours": round((time.time() - psutil.boot_time()) / 3600, 1),
            "boot_time": datetime.fromtimestamp(psutil.boot_time()).strftime("%Y-%m-%d %H:%M"),
            "process_count": len(psutil.pids()),
        }

    def get_system_info(self) -> str:
        t = self.get_telemetry_dict()
        disk_lines = "\n".join(f"  - {d['mount']} {d['used_gb']} GB / {d['total_gb']} GB ({d['percent']}%)" for d in t["disks"])
        batt_str = f"{t['battery']['percent']}% ({'Plugged In' if t['battery']['plugged'] else 'On Battery'})" if t["battery"] else "AC Desktop"
        gpu = ""
        try:
            r = subprocess.run(["nvidia-smi", "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu", "--format=csv,noheader"],
                               capture_output=True, text=True, timeout=2, creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0)
            if r.returncode == 0 and r.stdout.strip():
                gpu = f"\n• **GPU**: {r.stdout.strip()}"
        except Exception:
            pass
        return (
            f"### System Telemetry — {t['hostname']} ({t['ip']})\n"
            f"• **CPU**: {t['cpu_percent']}% across {t['cpu_cores']} cores {t['cpu_per_core']}\n"
            f"• **RAM**: {t['ram_used_gb']} / {t['ram_total_gb']} GB ({t['ram_percent']}%) • Swap: {t['swap_percent']}%\n"
            f"• **Disks**:\n{disk_lines}\n"
            f"• **Battery**: {batt_str}\n"
            f"• **Network I/O**: ↑ {t['net_sent_mb']} MB / ↓ {t['net_recv_mb']} MB\n"
            f"• **Uptime**: {t['uptime_hours']} hrs (boot {t['boot_time']}) • {t['process_count']} processes"
            f"{gpu}"
        )

    def get_processes_list(self, sort_by: str = "memory", limit: int = 18, filter_name: str = "") -> list[dict[str, Any]]:
        procs = []
        fl = filter_name.lower().strip()
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_percent", "memory_info"]):
            try:
                info = p.info
                if fl and fl not in (info.get("name") or "").lower():
                    continue
                rss_mb = round(info["memory_info"].rss / 1024**2, 1) if info.get("memory_info") else 0.0
                procs.append({
                    "pid": info["pid"],
                    "name": info.get("name") or "?",
                    "ram_percent": round(info.get("memory_percent") or 0.0, 1),
                    "ram_mb": rss_mb,
                    "cpu_percent": round(info.get("cpu_percent") or 0.0, 1),
                })
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        key = "cpu_percent" if sort_by == "cpu" else "ram_percent"
        procs.sort(key=lambda x: x[key], reverse=True)
        return procs[:max(1, min(60, int(limit)))]

    def list_processes(self, sort_by: str = "memory", limit: int = 15, filter_name: str = "") -> str:
        procs = self.get_processes_list(sort_by=sort_by, limit=limit, filter_name=filter_name)
        lines = [f"{'PID':<8} {'Process':<30} {'RAM MB':<10} {'RAM %':<7} {'CPU %':<7}"]
        for p in procs:
            lines.append(f"{p['pid']:<8} {p['name'][:28]:<30} {p['ram_mb']:<10} {p['ram_percent']:<7} {p['cpu_percent']:<7}")
        return "Active Processes:\n" + "\n".join(lines)

    def kill_process(self, name_or_pid: str) -> str:
        s = str(name_or_pid).strip()
        if s.isdigit():
            p = psutil.Process(int(s))
            pname = p.name()
            p.terminate()
            return f"Terminated PID {s} ({pname})."
        killed = []
        for p in psutil.process_iter(["pid", "name"]):
            try:
                if s.lower() in (p.info.get("name") or "").lower():
                    p.terminate()
                    killed.append(f"{p.info['name']}({p.info['pid']})")
            except Exception:
                continue
        return f"Terminated {len(killed)} process(es): {', '.join(killed[:10])}" if killed else f"No process matching '{s}' found."

    def _enum_visible_windows(self) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        if win32gui is not None:
            def _cb(hwnd, _):
                if win32gui.IsWindowVisible(hwnd):
                    title = win32gui.GetWindowText(hwnd).strip()
                    if title and title not in ("Program Manager", "Default IME", "MSCTFIME UI"):
                        pid = 0
                        try:
                            _, pid = win32process.GetWindowThreadProcessId(hwnd)
                        except Exception:
                            pass
                        items.append({"hwnd": hwnd, "pid": pid, "title": title})
            win32gui.EnumWindows(_cb, None)
        return items

    def list_windows(self) -> str:
        wins = self._enum_visible_windows()
        if wins:
            return "Open Windows:\n" + "\n".join(f"• [PID {w['pid']}] {w['title']}" for w in wins[:35])
        # PowerShell fallback if called outside interactive win32 session
        return self.execute_command("Get-Process | Where-Object { $_.MainWindowTitle } | Select-Object Id, ProcessName, MainWindowTitle | Format-Table -AutoSize")

    def focus_window(self, title: str) -> str:
        if not win32gui:
            return "win32gui unavailable."
        t_low = title.lower()
        for w in self._enum_visible_windows():
            if t_low in w["title"].lower():
                hwnd = w["hwnd"]
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                return f"Focused window: {w['title']}"
        return f"No open window matching '{title}'."

    def window_action(self, title: str, action: str) -> str:
        if not win32gui:
            return "win32gui unavailable."
        t_low = title.lower()
        act_map = {
            "minimize": win32con.SW_MINIMIZE,
            "maximize": win32con.SW_MAXIMIZE,
            "restore": win32con.SW_RESTORE,
        }
        for w in self._enum_visible_windows():
            if t_low in w["title"].lower():
                hwnd = w["hwnd"]
                if action == "close":
                    win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                else:
                    win32gui.ShowWindow(hwnd, act_map[action])
                return f"Performed '{action}' on window: {w['title']}"
        return f"No open window matching '{title}'."

    # ═══════════════════════════════════════════════════════════════════
    #  6. HARDWARE, VISION & DESKTOP AUTOMATION
    # ═══════════════════════════════════════════════════════════════════

    def control_system(self, action: str, target: str = "") -> str:
        act = action.lower().strip()
        tgt = str(target or "").strip()

        if act == "volume_set":
            level = max(0, min(100, int(float(tgt or "50"))))
            try:
                ep = _get_pycaw_volume()
                ep.SetMasterVolumeLevelScalar(level / 100.0, None)
                return f"System master volume set to {level}%."
            except Exception as e:
                return f"Failed to set exact volume: {e}"

        if act == "volume_get":
            try:
                ep = _get_pycaw_volume()
                pct = round(ep.GetMasterVolumeLevelScalar() * 100)
                muted = bool(ep.GetMute())
                return f"Volume: {pct}% ({'Muted' if muted else 'Active'})"
            except Exception as e:
                return f"Failed to read volume: {e}"

        if act == "volume_mute":
            try:
                ep = _get_pycaw_volume()
                cur = bool(ep.GetMute())
                ep.SetMute(0 if cur else 1, None)
                return f"System audio {'unmuted' if cur else 'muted'}."
            except Exception:
                if pyautogui:
                    pyautogui.press("volumemute")
                    return "Toggled volume mute."
                return "Audio control unavailable."

        if act == "volume_up" and pyautogui:
            for _ in range(5):
                pyautogui.press("volumeup")
            return "Increased volume."

        if act == "volume_down" and pyautogui:
            for _ in range(5):
                pyautogui.press("volumedown")
            return "Decreased volume."

        if act == "brightness_set":
            level = max(0, min(100, int(float(tgt or "70"))))
            import screen_brightness_control as sbc
            sbc.set_brightness(level)
            return f"Screen brightness set to {level}%."

        if act == "brightness_get":
            import screen_brightness_control as sbc
            return f"Screen brightness: {sbc.get_brightness()}%"

        if act == "lock_screen":
            subprocess.Popen(["rundll32.exe", "user32.dll,LockWorkStation"])
            return "Workstation locked."

        if act == "sleep_pc":
            subprocess.Popen(["rundll32.exe", "powrprof.dll,SetSuspendState", "0,1,0"])
            return "Putting PC to sleep."

        if act == "empty_recycle_bin":
            self.execute_command("Clear-RecycleBin -Force -ErrorAction SilentlyContinue")
            return "Windows Recycle Bin emptied."

        if act == "open_app":
            aliases = {
                "notepad": "notepad.exe", "calculator": "calc.exe", "calc": "calc.exe",
                "chrome": "chrome", "edge": "msedge", "firefox": "firefox", "brave": "brave",
                "terminal": "wt.exe", "cmd": "cmd.exe", "powershell": "powershell.exe",
                "vscode": "code", "code": "code", "explorer": "explorer.exe",
                "task manager": "taskmgr.exe", "taskmgr": "taskmgr.exe",
                "spotify": "spotify:", "discord": "discord:", "whatsapp": "whatsapp:",
                "word": "winword", "excel": "excel", "powerpoint": "powerpnt",
                "settings": "ms-settings:", "camera": "microsoft.windows.camera:",
                "paint": "mspaint.exe", "snip": "ms-screenclip:",
            }
            exe = aliases.get(tgt.lower())
            if exe:
                subprocess.Popen(["cmd", "/c", "start", "", exe], shell=False)
                return f"Launched {tgt}."
            shortcut = _discover_start_menu_app(tgt)
            if shortcut:
                os.startfile(shortcut)
                return f"Launched '{Path(shortcut).stem}' from Start Menu."
            subprocess.Popen(["cmd", "/c", "start", "", tgt], shell=False)
            return f"Attempted to launch '{tgt}'."

        if act == "close_app":
            return self.kill_process(tgt)

        return f"Unknown system action: {action}"

    def take_screenshot(self, filename: str = "") -> str:
        if not pyautogui:
            return "pyautogui unavailable for screenshots."
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        fname = filename.strip() if filename else f"astryx_{int(time.time())}.png"
        if not fname.lower().endswith(".png"):
            fname += ".png"
        out = SCREENSHOTS_DIR / fname
        img = pyautogui.screenshot()
        img.save(str(out))
        return f"Screenshot saved to: {out}"

    def inspect_screen(self, question: str = "Describe what is on screen and any errors or notable details.") -> dict[str, Any]:
        if not pyautogui:
            return {"text": "pyautogui unavailable for screen capture."}
        SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        out = SCREENSHOTS_DIR / f"vision_{int(time.time())}.png"
        pyautogui.screenshot().save(str(out))
        data_url = _image_to_data_url(out)
        return {
            "__vision_image__": data_url,
            "text": f"Captured live screen to {out}. Image attached for visual inspection. Focus question: {question}",
        }

    def inspect_image(self, path: str, question: str = "Analyze this image thoroughly.") -> dict[str, Any]:
        p = _resolve_path(path)
        if not p.exists():
            return {"text": f"Image not found: {p}"}
        data_url = _image_to_data_url(p)
        return {
            "__vision_image__": data_url,
            "text": f"Loaded image {p}. Image attached for visual inspection. Focus question: {question}",
        }

    def get_clipboard(self) -> str:
        return pyperclip.paste() or "(clipboard is empty)"

    def set_clipboard(self, text: str) -> str:
        pyperclip.copy(text)
        return f"Copied {len(text):,} chars to clipboard."

    def type_text(self, text: str, press_enter: bool = False) -> str:
        if not pyautogui:
            return "pyautogui unavailable."
        pyautogui.write(text, interval=0.015)
        if press_enter:
            pyautogui.press("enter")
        return f"Typed {len(text)} chars{' + Enter' if press_enter else ''}."

    def click_screen(self, x: int, y: int, button: str = "left") -> str:
        if not pyautogui:
            return "pyautogui unavailable."
        if button == "double":
            pyautogui.doubleClick(int(x), int(y))
        else:
            pyautogui.click(int(x), int(y), button=button)
        return f"Clicked ({x}, {y}) with {button} button."

    def press_hotkey(self, keys: str) -> str:
        if not pyautogui:
            return "pyautogui unavailable."
        combo = [k.strip().lower() for k in keys.split(",") if k.strip()]
        pyautogui.hotkey(*combo)
        return f"Pressed hotkey: {' + '.join(combo)}"

    # ═══════════════════════════════════════════════════════════════════
    #  7. TASKS, REMINDERS, TIME, MATH & SECRETS
    # ═══════════════════════════════════════════════════════════════════

    def create_task(self, title: str, notes: str = "", priority: str = "medium", due_at: str = "") -> str:
        t = conversation_store.create_task(title, notes=notes, priority=priority, due_at=due_at)
        return f"Task created (id={t['id']}, priority={t['priority']}): {t['title']}"

    def list_tasks(self, status: str = "open") -> str:
        st = None if status == "all" else status
        tasks = conversation_store.list_tasks(status=st)
        if not tasks:
            return "No tasks found."
        return "### Tasks\n" + "\n".join(
            f"• [{t['status'].upper()} | {t['priority'].upper()} | {t['id']}] {t['title']}" + (f" (due {t['due_at']})" if t['due_at'] else "")
            for t in tasks
        )

    def complete_task(self, task_id_or_title: str) -> str:
        t = conversation_store.complete_task(task_id_or_title, done=True)
        return f"Completed task: {t['title']}" if t else f"Task not found: {task_id_or_title}"

    def delete_task(self, task_id: str) -> str:
        return f"Deleted task {task_id}." if conversation_store.delete_task(task_id) else f"Task not found: {task_id}"

    def create_reminder(self, message: str, when: str, repeat: str = "none") -> str:
        trig = _parse_trigger_time(when)
        r = conversation_store.create_reminder(message, trig, repeat=repeat)
        return f"Reminder set (id={r['id']}) for {r['trigger_at']} (repeat={r['repeat']}): {r['message']}"

    def list_reminders(self) -> str:
        rems = conversation_store.list_reminders(include_fired=False)
        if not rems:
            return "No active reminders."
        return "### Upcoming Reminders\n" + "\n".join(
            f"• [{r['id']}] {r['trigger_at']} ({r['repeat']}): {r['message']}" for r in rems
        )

    def delete_reminder(self, rem_id: str) -> str:
        return f"Deleted reminder {rem_id}." if conversation_store.delete_reminder(rem_id) else f"Reminder not found: {rem_id}"

    def get_datetime(self) -> str:
        now = datetime.now().astimezone()
        return f"Local Time: {now.strftime('%A, %B %d, %Y %H:%M:%S %Z (UTC%z)')} | ISO: {now.isoformat(timespec='seconds')}"

    def calculate(self, expression: str) -> str:
        return f"{expression} = {_safe_eval_expr(expression)}"

    def manage_secret(self, action: str, service: str = "", username: str = "", value: str = "") -> str:
        a = action.lower()
        if a == "list":
            items = security_manager.list_secrets()
            return json.dumps(items, indent=2) if items else "Vault is empty."
        if a == "store":
            return security_manager.store_secret(service, username, value)
        if a == "get":
            return security_manager.get_secret(service, username)
        if a == "delete":
            return security_manager.delete_secret(service, username)
        return f"Unknown vault action: {action}"


tool_registry = ToolRegistry()
