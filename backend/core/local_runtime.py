"""Local runtime — Astryx keeps working offline, with no manual LM Studio step.

When the internet drops (or no Groq key is set) a local model is loaded automatically:

  1. LM Studio's server already running with a model loaded  → use it (the user's own choice).
  2. A GGUF in ~/.lmstudio/models that fits in free memory    → load it in-process with llama.cpp.
                                                               No LM Studio window, no extra process.
  3. No built-in fit, but an LM Studio model fits              → start LM Studio *headless* through its
                                                               `lms` CLI and load the model there.
  4. Nothing "fits"                                            → the smallest GGUF anyway (memory-mapped,
                                                               slower, but answers instead of failing).

Chat models are ranked by quality; the best one that fits the RAM budget wins. When the connection has
been back for RELEASE_AFTER_S, the local model is unloaded to give the memory back.
"""

from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import psutil
import structlog

from config import settings

logger = structlog.get_logger(__name__)

RELEASE_AFTER_S = 600
LMS_PORT = 1234
# Best first. Matched against GGUF file names (case-insensitive); unknown chat models rank after these by size.
QUALITY = ["qwen2.5-7b-instruct", "phi-4-mini-instruct", "qwen2.5-3b-instruct", "llama-3.2-3b-instruct",
           "phi-3-mini", "gemma-2-2b", "llama-3.2-1b-instruct", "qwen2.5-1.5b-instruct", "qwen2.5-0.5b-instruct"]
_NOT_CHAT = re.compile(r"embed|mmproj|-vl-|vision|whisper|clip|rerank", re.IGNORECASE)


def _lms_exe() -> str | None:
    p = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    return str(p) if p.exists() else shutil.which("lms")


def _budget_bytes() -> int:
    """Memory we're willing to give a local model: what's available, minus a reserve for the rest of Astryx."""
    return psutil.virtual_memory().available - 900 * 2**20


def _rank(name: str) -> int:
    low = name.lower()
    return next((i for i, q in enumerate(QUALITY) if q in low), len(QUALITY))


def native_candidates() -> list[Path]:
    root = Path(settings.LOCAL_MODELS_DIR)
    files = [p for p in root.glob("**/*.gguf") if not _NOT_CHAT.search(p.name)] if root.exists() else []
    return sorted(files, key=lambda p: (_rank(p.name), -p.stat().st_size))


def _needs(size: int) -> int:
    # weights + KV cache for LOCAL_CONTEXT tokens + runtime overhead
    return int(size * 1.15) + settings.LOCAL_CONTEXT * 40_000 + 250 * 2**20


class LocalRuntime:
    def __init__(self) -> None:
        self.engine: str | None = None      # "lmstudio" | "native"
        self.model: str = ""                # LM Studio identifier, or GGUF stem for native
        self.status: str = "idle"           # idle | loading | ready | error
        self.detail: str = ""
        self._we_loaded_lms = False
        self._lock = asyncio.Lock()
        self._release_task: asyncio.Task | None = None

    async def _broadcast(self) -> None:
        from api.websockets import ws_manager
        await ws_manager.broadcast_typed("local_model", self.state())

    def state(self) -> dict:
        return {"engine": self.engine, "model": self.model, "status": self.status, "detail": self.detail}

    # ─── LM Studio (headless) ────────────────────────────────
    async def _lms(self, *args: str, timeout: float = 120) -> tuple[int, str]:
        exe = _lms_exe()
        if not exe:
            return 1, "lms not installed"
        proc = await asyncio.create_subprocess_exec(exe, *args, stdout=asyncio.subprocess.PIPE,
                                                    stderr=asyncio.subprocess.STDOUT)
        try:
            out, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
        except asyncio.TimeoutError:
            proc.kill()
            return 1, "timed out"
        return proc.returncode or 0, out.decode("utf-8", "ignore")

    async def _lms_loaded_llm(self) -> str | None:
        """Identifier of an LLM already loaded in a running LM Studio server, if any."""
        import httpx
        try:
            async with httpx.AsyncClient(timeout=1.5) as c:
                r = await c.get(f"http://127.0.0.1:{LMS_PORT}/api/v0/models")
                if r.status_code == 200:
                    for m in r.json().get("data", []):
                        if m.get("state") == "loaded" and m.get("type") in ("llm", "vlm"):
                            return m["id"]
        except Exception:
            pass
        return None

    async def _lms_candidates(self) -> list[dict]:
        code, out = await self._lms("ls", "--json", timeout=30)
        if code != 0:
            return []
        try:
            models = json.loads(out[out.index("["):])
        except ValueError:
            return []
        return sorted((m for m in models if m.get("type") == "llm"), key=lambda m: m.get("sizeBytes", 0))

    async def _start_lms_with(self, key: str) -> bool:
        await self._lms("server", "start", "--port", str(LMS_PORT), timeout=60)
        code, out = await self._lms("load", key, "-y", "-c", str(settings.LOCAL_CONTEXT),
                                    "--identifier", "astryx-local", timeout=300)
        if code != 0:
            logger.warning("lms_load_failed", model=key, output=out[-300:])
            return False
        self._we_loaded_lms = True
        return True

    # ─── Choose & load ────────────────────────────────────────
    async def warm(self, reason: str = "") -> dict:
        """Make sure a local model is ready. Safe to call repeatedly."""
        async with self._lock:
            if self.status == "ready":
                return self.state()
            self.status, self.detail = "loading", f"Preparing local model ({reason or 'offline'})"
            await self._broadcast()
            try:
                await self._choose_and_load()
                self.status = "ready"
                self.detail = f"{self.model} via {'LM Studio (headless)' if self.engine == 'lmstudio' else 'built-in llama.cpp'}"
                logger.info("local_model_ready", engine=self.engine, model=self.model, reason=reason)
            except Exception as e:
                self.status, self.detail = "error", str(e)[:200]
                logger.error("local_model_failed", error=str(e))
            await self._broadcast()
            return self.state()

    async def _choose_and_load(self) -> None:
        # 1. LM Studio already serving a model the user loaded
        loaded = await self._lms_loaded_llm()
        if loaded:
            self.engine, self.model = "lmstudio", loaded
            return

        budget = _budget_bytes()
        natives = native_candidates()
        fitting = [p for p in natives if _needs(p.stat().st_size) <= budget]
        # 2. Best built-in model that fits (a file this llama.cpp build can't read is skipped, not fatal)
        for path in fitting:
            try:
                await self._load_native(path)
                return
            except Exception as e:
                logger.warning("native_candidate_failed", model=path.name, error=str(e)[:160])
        # 3. An LM Studio model that fits, run headless
        for m in await self._lms_candidates():
            if _needs(m.get("sizeBytes", 1 << 40)) <= budget and await self._start_lms_with(m["modelKey"]):
                self.engine, self.model = "lmstudio", "astryx-local"
                return
        # 4. Smallest built-in models regardless (memory-mapped: slower, still answers)
        for path in sorted(natives, key=lambda p: p.stat().st_size)[:3]:
            try:
                await self._load_native(path)
                return
            except Exception as e:
                logger.warning("native_candidate_failed", model=path.name, error=str(e)[:160])
        raise RuntimeError(f"No usable local chat model in {settings.LOCAL_MODELS_DIR}")

    async def _load_native(self, path: Path) -> None:
        from core.model_manager import model_manager
        model_manager.pinned_model = path.stem      # stop the cooldown from swapping it away
        if not await model_manager.ensure_model(path.stem) or model_manager.llm is None:
            raise RuntimeError(f"llama.cpp could not load {path.name}")
        self.engine, self.model = "native", path.stem

    # ─── Release when back online ─────────────────────────────
    def on_connectivity(self, online: bool) -> None:
        if self._release_task and not self._release_task.done():
            self._release_task.cancel()
        if not online:
            asyncio.create_task(self.warm("connection lost"))
        elif self.status == "ready" and settings.GROQ_API_KEY.strip():
            self._release_task = asyncio.create_task(self._release_later())

    async def _release_later(self) -> None:
        await asyncio.sleep(RELEASE_AFTER_S)
        await self.release()

    async def release(self) -> None:
        from core.model_manager import model_manager
        async with self._lock:
            if self.engine == "native":
                model_manager.pinned_model = ""
                await model_manager.unload()
            elif self.engine == "lmstudio" and self._we_loaded_lms:
                await self._lms("unload", "--all", timeout=60)
                self._we_loaded_lms = False
            logger.info("local_model_released", engine=self.engine, model=self.model)
            self.engine, self.model, self.status, self.detail = None, "", "idle", "Released — back on cloud models"
        await self._broadcast()


local_runtime = LocalRuntime()
