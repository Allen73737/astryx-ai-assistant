"""AI providers — extra brains beside Groq.

Each provider speaks the OpenAI chat format. A key is pasted once in the Autopilot panel (kept in Windows
Credential Manager, never in a file) or set as JARVIS_<NAME>_API_KEY. The model is picked from the list the
provider itself publishes, so nothing here goes stale when they release a new one; it can be overridden.

core/local_llm_client.py addresses a provider as the model name "@gemini", "@cerebras"…
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

import aiohttp
import structlog

from config import settings

logger = structlog.get_logger(__name__)

STORE = Path(__file__).resolve().parent.parent / "data" / "providers.json"   # models and custom URL; no keys
_SERVICE = "Astryx_AI_Provider"

# prefer: first pattern that matches any published model wins; among its matches the highest version is used.
# context: prompt tokens we allow ourselves. vision: accepts images.
PRESETS: dict[str, dict] = {
    "gemini": {"label": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai",
               "keys_at": "aistudio.google.com/apikey", "context": 100_000, "vision": True,
               "prefer": [r"^gemini-flash-latest$", r"^gemini-[\d.]+-flash$", r"^gemini-[\d.]+-flash(?!.*(lite|image|tts|live|audio))"]},
    "cerebras": {"label": "Cerebras", "url": "https://api.cerebras.ai/v1", "keys_at": "cloud.cerebras.ai",
                 "context": 30_000, "vision": False,
                 "prefer": [r"gpt-oss-120b", r"glm", r"qwen.*(235b|instruct)", r"llama.*70b"]},
    "openrouter": {"label": "OpenRouter (free models)", "url": "https://openrouter.ai/api/v1",
                   "keys_at": "openrouter.ai/keys", "context": 30_000, "vision": False,
                   "prefer": [r"^openrouter/free$", r"gpt-oss-120b:free", r"(deepseek|qwen|glm|llama).*:free$", r":free$"]},
    "mistral": {"label": "Mistral", "url": "https://api.mistral.ai/v1", "keys_at": "console.mistral.ai",
                "context": 60_000, "vision": False,
                "prefer": [r"^mistral-large-latest$", r"^mistral-medium-latest$", r"^mistral-small-latest$"]},
    "custom": {"label": "Any OpenAI-compatible service", "url": "", "keys_at": "", "context": 60_000,
               "vision": False, "prefer": [r"."]},
}


def _version(model: str) -> tuple:
    return tuple(int(n) for n in re.findall(r"\d+", model)[:3])


def pick_model(name: str, models: list[str]) -> str:
    for rx in PRESETS[name]["prefer"]:
        hits = [m for m in models if re.search(rx, m)]
        if hits:
            return max(hits, key=_version)
    return ""


class Providers:
    def __init__(self) -> None:
        self._keys: dict[str, str] = {}
        self._loaded = False
        try:
            self._conf: dict = json.loads(STORE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            self._conf = {}
        self.errors: dict[str, str] = {}

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for name in PRESETS:
            key = getattr(settings, f"{name.upper()}_API_KEY", "").strip()
            if not key:
                try:
                    import keyring
                    key = keyring.get_password(_SERVICE, name) or ""
                except Exception as e:
                    logger.warning("provider_key_read_failed", provider=name, error=str(e)[:100])
            if key:
                self._keys[name] = key

    def _save(self) -> None:
        tmp = STORE.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._conf, indent=2), encoding="utf-8")
        os.replace(tmp, STORE)

    def url(self, name: str) -> str:
        return (PRESETS[name]["url"] or self._conf.get(name, {}).get("url", "")).rstrip("/")

    def model(self, name: str) -> str:
        return self._conf.get(name, {}).get("model", "")

    def active(self) -> list[str]:
        """Connected providers, in the order they are tried."""
        self._load()
        return [n for n in PRESETS if n in self._keys and self.model(n) and self.url(n) and n not in self.errors]

    def endpoint(self, name: str) -> tuple[str, str, str]:
        self._load()
        return self.url(name), self._keys.get(name, ""), self.model(name)

    def vision(self) -> list[str]:
        return [n for n in self.active() if PRESETS[n]["vision"]]

    def reject(self, name: str, why: str) -> None:
        """The key stopped working: leave the provider out until it is reconnected or Astryx restarts."""
        self.errors[name] = why
        logger.warning("provider_disabled", provider=name, reason=why)

    async def connect(self, name: str, key: str, url: str = "", model: str = "") -> str:
        """Check a key by listing the provider's models, choose one, prove it answers, then save it."""
        if name not in PRESETS:
            return "Unknown provider."
        self._load()
        key = key.strip() or self._keys.get(name, "")
        base = (PRESETS[name]["url"] or url.strip() or self.url(name)).rstrip("/")
        if not key:
            return "Paste an API key first."
        if not re.match(r"https://|http://(localhost|127\.0\.0\.1)[:/]", base):
            return "The address must start with https:// (or be on this computer)."
        headers = {"Authorization": f"Bearer {key}"}
        try:
            async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=25), headers=headers) as s:
                async with s.get(f"{base}/models") as r:
                    if r.status in (400, 401, 403):
                        return f"{PRESETS[name]['label']} refused that key."
                    data = await r.json(content_type=None) if r.status == 200 else {}
                models = [str(m.get("id", "")).removeprefix("models/") for m in data.get("data", [])]
                chosen = model.strip() or pick_model(name, models)
                if not chosen:
                    return "Couldn't choose a model automatically; type a model name."
                async with s.post(f"{base}/chat/completions", json={
                        "model": chosen, "max_tokens": 300, "messages": [{"role": "user", "content": "Reply with: ok"}]}) as r:
                    if r.status != 200:
                        return f"The key works, but {chosen} answered with error {r.status}. Try another model name."
        except (aiohttp.ClientError, TimeoutError, ValueError) as e:
            return f"Couldn't reach {PRESETS[name]['label']}: {type(e).__name__}."
        import keyring
        keyring.set_password(_SERVICE, name, key)
        self._keys[name] = key
        self._conf[name] = {"model": chosen, **({"url": base} if name == "custom" else {})}
        self._save()
        self.errors.pop(name, None)
        return f"Connected {PRESETS[name]['label']} using {chosen}."

    async def connect_from_env(self) -> None:
        """Keys given in backend/.env still need a model chosen once."""
        for name in PRESETS:
            key = getattr(settings, f"{name.upper()}_API_KEY", "").strip()
            if key and not self.model(name) and self.url(name):
                logger.info("provider_env_connect", provider=name, result=await self.connect(name, key))

    def disconnect(self, name: str) -> str:
        if name not in PRESETS:
            return "Unknown provider."
        self._load()
        try:
            import keyring
            keyring.delete_password(_SERVICE, name)
        except Exception:
            pass   # nothing was stored, or the key came from .env
        self._keys.pop(name, None)
        self._conf.pop(name, None)
        self.errors.pop(name, None)
        self._save()
        return f"Disconnected {PRESETS[name]['label']}."

    def listing(self) -> list[dict]:
        active = self.active()
        return [{"name": n, "label": p["label"], "keys_at": p["keys_at"], "connected": n in active,
                 "model": self.model(n), "error": self.errors.get(n, "")} for n, p in PRESETS.items()]


providers = Providers()
