"""Astryx Omega Configuration — Persistent Settings, Live Models & Absolute Paths"""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any
from dotenv import load_dotenv

# ── Absolute Paths (never lose memory when launched from another cwd!) ──
BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
MEMORY_DIR = BACKEND_DIR / "memory_data"
KNOWLEDGE_FOLDER = BACKEND_DIR / "knowledge_base"
AUDIT_LOG_FILE = MEMORY_DIR / "astryx_audit.log"
SETTINGS_FILE = MEMORY_DIR / "settings.json"
SCREENSHOTS_DIR = Path.home() / "Pictures" / "Astryx_Screenshots"

for _d in (MEMORY_DIR, KNOWLEDGE_FOLDER, SCREENSHOTS_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# Load local .env (and fall back cleanly to env vars)
load_dotenv(BACKEND_DIR / ".env")
if not os.environ.get("GROQ_API_KEY"):
    jarvis_env = Path("C:/My_Project/Jarvis/backend/.env")
    if jarvis_env.exists():
        load_dotenv(jarvis_env)

# ── Security & Network ──
LOCAL_ONLY = os.environ.get("LOCAL_ONLY", "false").lower() == "true"

# ── AI Endpoints ──
LM_STUDIO_URL = os.environ.get("LM_STUDIO_URL", "http://localhost:1234/v1/chat/completions")
LM_STUDIO_MODELS_URL = os.environ.get("LM_STUDIO_MODELS_URL", "http://localhost:1234/v1/models")
OLLAMA_URL = os.environ.get("OLLAMA_URL", "http://localhost:11434/v1/chat/completions")
OLLAMA_TAGS_URL = os.environ.get("OLLAMA_TAGS_URL", "http://localhost:11434/api/tags")

# ── Groq Cloud Engine (Verified Live Models) ──
GROQ_API_KEY = os.environ.get("GROQ_API_KEY") or os.environ.get("JARVIS_GROQ_API_KEY", "")
GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_AUDIO_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"

PRIMARY_MODEL = "openai/gpt-oss-120b"     # Deep reasoning + superior tool orchestration
FAST_MODEL = "qwen/qwen3.8-27b"           # Ultra-fast + multimodal vision + tool calling
FALLBACK_MODEL = "openai/gpt-oss-20b"     # Blazing lightweight backup
VISION_MODEL = "qwen/qwen3.8-27b"         # Verified live image/screen analysis
WHISPER_CLOUD_MODEL = "whisper-large-v3-turbo"

GROQ_MODELS = [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL]

MODE_MODEL_CHAINS: dict[str, list[str]] = {
    "auto": [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL],
    "omega": [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL],
    "turbo": [FAST_MODEL, FALLBACK_MODEL, PRIMARY_MODEL],
    "vision": [VISION_MODEL, PRIMARY_MODEL, FAST_MODEL],
    "swarm": [PRIMARY_MODEL, FAST_MODEL, FALLBACK_MODEL],
    "local": [],
}

# ── Voice Profiles ──
VOICE_PROFILES: dict[str, dict[str, str]] = {
    "christopher": {"id": "en-US-ChristopherNeural", "label": "Christopher (US Male — Executive)", "lang": "en"},
    "andrew": {"id": "en-US-AndrewMultilingualNeural", "label": "Andrew (Multilingual Natural)", "lang": "en"},
    "ava": {"id": "en-US-AvaMultilingualNeural", "label": "Ava (Multilingual Warm)", "lang": "en"},
    "ryan": {"id": "en-GB-RyanNeural", "label": "Ryan (British Butler — JARVIS)", "lang": "en"},
    "sonia": {"id": "en-GB-SoniaNeural", "label": "Sonia (British AI — FRIDAY)", "lang": "en"},
    "neerja": {"id": "en-IN-NeerjaExpressiveNeural", "label": "Neerja (Indian English Expressive)", "lang": "en"},
    "midhun": {"id": "ml-IN-MidhunNeural", "label": "Midhun (Malayalam Male)", "lang": "ml"},
    "sobhana": {"id": "ml-IN-SobhanaNeural", "label": "Sobhana (Malayalam Female)", "lang": "ml"},
}

# ── System Permissions ──
FULL_COMPUTER_ACCESS = True
ALLOW_COMMAND_EXECUTION = True
ALLOW_PYTHON_EXECUTION = True
ALLOW_FILE_SYSTEM_ACCESS = True
ALLOW_WEB_BROWSING = True

# ── Runtime Persistent Settings ──
DEFAULT_SETTINGS: dict[str, Any] = {
    "mode": "omega",                 # auto | omega | turbo | vision | swarm | local
    "local_only": LOCAL_ONLY,
    "tts_enabled": True,
    "voice_profile": "ryan",         # key in VOICE_PROFILES
    "voice_rate": 4,                 # -50 to +50 (%)
    "voice_pitch": 0,                # -20 to +20 (Hz)
    "whisper_engine": "auto",        # auto (Groq Turbo -> local) | groq | local
    "auto_memory": True,             # Auto-extract facts, preferences & graph triples
    "auto_compaction": True,         # Auto-summarize long conversations
    "proactive_sentinel": True,      # System health & reminder alerts
    "max_tool_steps": 16,            # Deep autonomous ReAct loop depth
    "reasoning_effort": "medium",    # low | medium | high (for gpt-oss models)
    "user_name": "",
    "custom_instructions": "",
    "safe_delete": True,             # Use Recycle Bin (send2trash) by default
    "clap_trigger": False,           # Optional clap-to-talk (off by default to avoid noise triggers)
    "theme": "omega-cyan",           # omega-cyan | stark-gold | crimson-friday | matrix-emerald
}


class SettingsManager:
    """Thread-safe persistent JSON configuration store."""

    def __init__(self, path: Path = SETTINGS_FILE):
        self.path = path
        self._lock = threading.RLock()
        self._data: dict[str, Any] = dict(DEFAULT_SETTINGS)
        self.load()

    def load(self) -> dict[str, Any]:
        with self._lock:
            if self.path.exists():
                try:
                    raw = json.loads(self.path.read_text(encoding="utf-8"))
                    if isinstance(raw, dict):
                        self._data = {**DEFAULT_SETTINGS, **raw}
                except Exception:
                    self._data = dict(DEFAULT_SETTINGS)
            else:
                self.save()
            return dict(self._data)

    def save(self) -> None:
        with self._lock:
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
            tmp.replace(self.path)

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._data.get(key, default)

    def get_all(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def update(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            for k, v in patch.items():
                if k in DEFAULT_SETTINGS:
                    self._data[k] = v
            self.save()
            return dict(self._data)


settings_manager = SettingsManager()
