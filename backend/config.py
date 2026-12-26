"""JARVIS-X Backend Configuration"""

from __future__ import annotations

import os
from pathlib import Path
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # ── Paths ──
    BASE_DIR: Path = Path(__file__).resolve().parent
    DATA_DIR: Path = BASE_DIR / "data"
    MODELS_DIR: Path = BASE_DIR.parent / "models"

    # ── Local Inference ──
    LOCAL_MODELS_DIR: Path = Path.home() / ".lmstudio" / "models"
    LOCAL_CONTEXT: int = 8192             # tokens for offline models (core/local_runtime.py)

    # ── Model Roster ──
    MODEL_CONVERSATION: str = "qwen2.5-0.5b-instruct-q4_k_m"
    MODEL_CODING: str = "Llama-3.2-1B-Instruct-Q4_K_M"
    MODEL_ROUTER: str = "qwen2.5-0.5b-instruct-q4_k_m"
    MODEL_VISION: str = "Qwen2.5-VL-7B-Instruct-Q4_K_M"
    MODEL_EMBEDDINGS: str = "nomic-embed-text-v1.5.Q4_K_M"
    DEFAULT_MODEL: str = "qwen2.5-0.5b-instruct-q4_k_m"

    # ── Groq API ──
    GROQ_API_KEY: str = ""
    GROQ_MODEL_CONVERSATION: str = "openai/gpt-oss-20b"
    GROQ_MODEL_CODING: str = "openai/gpt-oss-120b"
    GROQ_MODEL_ROUTER: str = "openai/gpt-oss-120b"
    GROQ_TIMEOUT_S: float = 6.0
    # Tokens per minute your Groq plan allows per model (free plan: 8000). Learned from Groq's replies at run time.
    GROQ_TPM: int = 8000
    # Vision (screen-aware help): first model that answers wins
    GROQ_MODELS_VISION: list[str] = ["qwen/qwen3.8-27b", "meta-llama/llama-4-scout-17b-16e-instruct"]

    # ── Other AI providers (optional) — easiest to connect in the Autopilot panel; see core/providers.py ──
    GEMINI_API_KEY: str = ""
    CEREBRAS_API_KEY: str = ""
    OPENROUTER_API_KEY: str = ""
    MISTRAL_API_KEY: str = ""
    CUSTOM_API_KEY: str = ""

    # ── Agent loop ──
    # Tool rounds per request: search → read → act → verify needs several, not one
    AGENT_MAX_STEPS: int = 6
    # Tool output fed back to the model is clipped to this many characters to keep context lean
    AGENT_OBSERVATION_CHARS: int = 6000

    # ── Voice output ──
    VOICE_OUTPUT_ENABLED: bool = True     # False = silent mode on start (replies shown, not spoken)

    # ── Personal data features (all local) ──
    ACTIVITY_LOG_ENABLED: bool = True     # foreground-window history for "what was I doing on…"
    FILE_INDEX_ENABLED: bool = True       # full-text index of Documents / Desktop / Downloads

    # ── Home Assistant (optional) ──
    HA_URL: str = ""                      # e.g. http://homeassistant.local:8123
    HA_TOKEN: str = ""                    # long-lived access token from your HA profile

    # ── Server ──
    HOST: str = "0.0.0.0"
    PORT: int = 8002
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:5174"]

    # ── Memory ──
    CHROMA_PERSIST_DIR: str = str(BASE_DIR / "data" / "chroma")
    SQLITE_DB_PATH: str = str(BASE_DIR / "data" / "jarvis.db")

    # ── Voice ──
    WAKE_WORD_MODEL: str = "hey_jarvis"
    STT_MODEL: str = "base"
    TTS_VOICE: str = "ml-IN-MidhunNeural"
    # English sentences are always read by a native English voice (never an Indian-English one).
    # Multilingual neural voices are Microsoft's most natural; en-GB-RyanNeural for a British butler.
    TTS_ENGLISH_VOICE: str = "en-US-AndrewMultilingualNeural"
    TTS_ENGLISH_VOICE_FEMALE: str = "en-US-AvaMultilingualNeural"
    # Malayalam speech is recognised by Google (Whisper misspells most Malayalam words). Audio goes to Google only
    # after the wake word or while dictating. False = Whisper only.
    STT_GOOGLE_MALAYALAM: bool = True
    MALAYALAM_TYPING_ENABLED: bool = True  # Manglish → മലയാളം in the message box (Google Input Tools)
    VAD_SENSITIVITY: int = 3  # 1 (most sensitive) to 10 (most strict)

    # ── Unsplash API (for PPT image downloads) ──
    # Get your own keys: https://unsplash.com/developers
    UNSPLASH_ACCESS_KEY: str = ""
    UNSPLASH_SECRET_KEY: str = ""  # Reserved for future OAuth use
    # Pexels (https://www.pexels.com/api/) — primary PPT image source (JARVIS_PEXELS_API_KEY)
    PEXELS_API_KEY: str = ""

    # ── Email (IMAP read / SMTP send) — Gmail: create an App Password at myaccount.google.com/apppasswords
    EMAIL_ADDRESS: str = ""
    EMAIL_APP_PASSWORD: str = ""
    EMAIL_IMAP_HOST: str = "imap.gmail.com"
    EMAIL_SMTP_HOST: str = "smtp.gmail.com"
    EMAIL_SMTP_PORT: int = 465

    # ── Calendar feeds — private iCal URLs, comma separated
    # (Google Calendar → Settings → your calendar → "Secret address in iCal format"; Outlook → Publish calendar)
    CALENDAR_ICS_URLS: str = ""

    # ── Swap Manager ──
    MODEL_SWAP_COOLDOWN_S: int = 30
    MODEL_SWAP_TIMEOUT_S: int = 30

    class Config:
        env_prefix = "JARVIS_"
        env_file = [str(Path(__file__).resolve().parent / ".env"), ".env"]
        extra = "ignore"


settings = Settings()

# Ensure data directories exist
os.makedirs(settings.DATA_DIR, exist_ok=True)
os.makedirs(settings.CHROMA_PERSIST_DIR, exist_ok=True)
