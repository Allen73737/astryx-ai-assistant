"""Local LLM Client — Wrapper around LM Studio, Groq API, and native llama.cpp for inference."""

from __future__ import annotations

import asyncio
import json
import re
import time
from typing import AsyncIterator, List, Dict, Optional, Any
import structlog
import aiohttp

from config import settings
from core.providers import PRESETS, providers

logger = structlog.get_logger(__name__)

MAX_LIMIT_WAIT_S = 25   # longest pause for a per-minute rate limit before using a local model


def estimate_tokens(text: str) -> int:
    """Rough token count; Malayalam and other Indic text costs about one token per character."""
    wide = sum(1 for c in text if ord(c) > 0x2FF)
    return (len(text) - wide) // 4 + wide + 4


def fit_tokens(messages: list[dict], budget: int) -> list[dict]:
    """Make a request fit the plan's per-minute allowance: drop the oldest turns first (the system prompt,
    the latest user message and everything after it stay), then clip whatever is still too long."""
    msgs = [dict(m) for m in messages]
    total = sum(estimate_tokens(m["content"]) for m in msgs)
    while total > budget:
        last_user = max((i for i, m in enumerate(msgs) if m["role"] == "user"), default=0)
        if last_user <= 1:
            break
        total -= estimate_tokens(msgs.pop(1)["content"])
    while total > budget:
        big = max(range(len(msgs)), key=lambda i: estimate_tokens(msgs[i]["content"]))
        text = msgs[big]["content"]
        if len(text) < 400:
            break
        # Keep both ends: instructions open a prompt, and the date/live context close it
        keep = int(len(text) * 0.85)
        msgs[big]["content"] = text[:keep * 2 // 3] + "\n…\n" + text[-(keep // 3):]
        total = sum(estimate_tokens(m["content"]) for m in msgs)
    return msgs


def recover_tool_call(error: object) -> str:
    """gpt-oss sometimes makes a native function call instead of writing the XML tag. Groq rejects that, but the
    error carries the call: turn it into the tag it meant, so the action isn't lost ('' if it isn't one of ours)."""
    from core.tool_catalog import TOOL_DOCS
    if not isinstance(error, dict) or error.get("code") != "tool_use_failed":
        return ""
    raw = str(error.get("failed_generation") or "")
    # Half-and-half output: the XML tag, or a bare word, inside the JSON
    tag = re.search(r"<([A-Z_]+)>([^<]*)</\1>", raw)
    if tag:
        return tag.group(0) if tag.group(1) in TOOL_DOCS else ""
    raw = re.sub(r'("arguments":\s*)([A-Za-z]\w*)\s*}', r'\1"\2"}', raw)
    try:
        call = json.loads(raw)
        name = str(call["name"]).rsplit(".", 1)[-1].upper()
        args = call.get("arguments", {})
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except json.JSONDecodeError:
                pass
        values = list(args.values()) if isinstance(args, dict) else args if isinstance(args, list) else [args]
        content = "|".join(json.dumps(v) if isinstance(v, (dict, list)) else str(v) for v in values)
    except (json.JSONDecodeError, KeyError, TypeError, AttributeError):
        return ""
    return f"<{name}>{content}</{name}>" if name in TOOL_DOCS and "<" not in content else ""


class LocalLLMClient:
    """Async client with 12-step fallback for robust inference."""

    def __init__(self):
        self.lm_studio_url = "http://localhost:1234/v1"
        self.groq_url = "https://api.groq.com/openai/v1"
        self.groq_api_key = settings.GROQ_API_KEY
        self._cooldown: dict[str, float] = {}   # model → monotonic time its rate limit resets
        self._tpm: dict[str, int] = {}          # model → tokens per minute, as reported by Groq
        
        self.fallback_chain = [
            "groq_primary",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
            "qwen/qwen3.8-27b",
            "lm_studio_primary",
            "lm_studio_conversation",
            "lm_studio_coding",
            "native_conversation",
            "native_coding",
            "local_echo_agent",
        ]

    async def _check_lm_studio(self) -> bool:
        """Check if LM Studio is running with fast timeout."""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"{self.lm_studio_url}/models", timeout=0.8) as resp:
                    return resp.status == 200
        except Exception:
            return False

    async def get_loaded_models(self) -> list[str]:
        """Get list of currently loaded model IDs from LM Studio."""
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(f"{self.lm_studio_url}/models", timeout=0.8) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return [m["id"] for m in data.get("data", [])]
        except Exception:
            pass
        return []

    # ── Rate limits ──
    def _fit_groq(self, messages: list[dict], model: str, max_tokens: int) -> list[dict]:
        if model.startswith("@"):
            return fit_tokens(messages, PRESETS[model[1:]]["context"])
        # Groq counts prompt + max_tokens against the per-minute allowance
        return fit_tokens(messages, max(1500, int(self._tpm.get(model, settings.GROQ_TPM) * 0.95) - max_tokens))

    @property
    def has_cloud(self) -> bool:
        return bool(self.groq_api_key.strip() or providers.active())

    def _endpoint(self, model: str) -> tuple[str, str, str]:
        """(base URL, key, model id) for a Groq model name or an "@provider"."""
        return providers.endpoint(model[1:]) if model.startswith("@") else (self.groq_url, self.groq_api_key, model)

    def _note_provider(self, model: str, status: int, headers, body: str) -> None:
        if status in (401, 403):
            providers.reject(model[1:], "The key was refused. Reconnect it in the Autopilot panel.")
        elif status == 429:
            try:
                wait = float(headers.get("retry-after") or 0)
            except ValueError:
                wait = 0
            daily = re.search(r"per ?day|daily|quota exceeded for the day", body, re.IGNORECASE)
            self._cooldown[model] = time.monotonic() + (wait or (3600 if daily else 30))
            logger.warning("provider_rate_limited", model=model, daily=bool(daily))

    def _note_limits(self, model: str, status: int, headers) -> None:
        if model.startswith("@"):
            return
        try:
            self._tpm[model] = int(headers.get("x-ratelimit-limit-tokens") or self._tpm.get(model, settings.GROQ_TPM))
            if status == 429:
                wait = float(headers.get("retry-after") or 10)
                self._cooldown[model] = time.monotonic() + wait
                logger.warning("groq_rate_limited", model=model, retry_after=wait)
        except (TypeError, ValueError):
            pass

    def _cooling(self, model: str) -> float:
        return max(0.0, self._cooldown.get(model, 0.0) - time.monotonic())

    async def _wait_for_cloud(self) -> bool:
        """Every cloud model is rate-limited. A short wait for a strong model beats an instant answer from a
        0.5B local one. False when the limit is a daily one."""
        waits = [w for w in (self._cooling(m) for m in self._cooldown) if w > 0]
        if not waits or min(waits) > MAX_LIMIT_WAIT_S:
            return False
        logger.info("waiting_for_rate_limit", seconds=round(min(waits), 1))
        await asyncio.sleep(min(waits) + 0.3)
        return True

    async def quick(self, messages: list[dict[str, str]], max_tokens: int = 400) -> str | None:
        """One small, fast helper call (translation, classification). None instead of falling back."""
        if self._offline():
            return None
        # Not Qwen: in testing it dropped a Malayalam "don't" and turned it into "delete this file"
        extra = [f"@{n}" for n in providers.active()]
        for model in (settings.GROQ_MODEL_CONVERSATION, settings.GROQ_MODEL_CODING, *extra):
            if not self._cooling(model):
                out = await self._attempt_groq_inference(messages, model, 0.0, max_tokens, "low")
                if out:
                    return re.sub(r"<think>.*?</think>", "", out, flags=re.DOTALL).strip()
        return None

    async def _attempt_groq_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int, reasoning_effort: str | None = None) -> str | None:
        """Attempt to get a completion from Groq with fast connection failover and robust read timeout."""
        url, key, model_id = self._endpoint(model)
        if not key:
            return None
        
        payload = {
            "model": model_id,
            "messages": self._fit_groq(messages, model, max_tokens),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False
        }
        if reasoning_effort and model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = reasoning_effort  # fewer hidden reasoning tokens = faster replies
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        }
        # Fast connect timeout (3.5s) for offline failover; generous total read timeout (30s)
        timeout = aiohttp.ClientTimeout(total=30.0, connect=3.5, sock_connect=3.5, sock_read=15.0)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(f"{url}/chat/completions", json=payload, headers=headers) as resp:
                    self._note_limits(model, resp.status, resp.headers)
                    if resp.status == 200:
                        data = await resp.json()
                        return data["choices"][0]["message"]["content"]
                    else:
                        if model.startswith("@"):
                            self._note_provider(model, resp.status, resp.headers, await resp.text())
                        elif resp.status == 400:
                            call = recover_tool_call((await resp.json()).get("error"))
                            if call:
                                return call
                        logger.warning("groq_error", model=model, status=resp.status)
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning("groq_fast_timeout_or_offline", model=model, error=str(e))
        except Exception as e:
            logger.warning("groq_exception", model=model, error=str(e))
        return None

    async def _attempt_groq_stream_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int, reasoning_effort: str | None = None) -> AsyncIterator[str] | None:
        """Attempt to get a streaming completion from Groq with fast connection failover."""
        url, key, model_id = self._endpoint(model)
        if not key:
            return None
            
        payload = {
            "model": model_id,
            "messages": self._fit_groq(messages, model, max_tokens),
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True
        }
        if reasoning_effort and model.startswith("openai/gpt-oss"):
            payload["reasoning_effort"] = reasoning_effort
        headers = {
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json"
        }
        # Fast connect timeout (3.5s) for offline failover; stream lifecycle timeout (60s)
        timeout = aiohttp.ClientTimeout(total=60.0, connect=3.5, sock_connect=3.5, sock_read=15.0)
        
        session = None
        try:
            session = aiohttp.ClientSession(timeout=timeout)
            resp = await session.post(f"{url}/chat/completions", json=payload, headers=headers)
            
            self._note_limits(model, resp.status, resp.headers)
            if resp.status != 200 and model.startswith("@"):
                self._note_provider(model, resp.status, resp.headers, await resp.text())
            elif resp.status == 400:
                call = recover_tool_call((await resp.json()).get("error"))
                if call:
                    resp.close()
                    await session.close()

                    async def recovered():
                        yield call
                    return recovered()
            if resp.status != 200:
                logger.warning("groq_stream_error", model=model, status=resp.status)
                resp.close()
                await session.close()
                return None

            async def stream_generator():
                try:
                    async for line in resp.content:
                        if not line:
                            continue
                        decoded_line = line.decode('utf-8').strip()
                        if decoded_line.startswith("data: "):
                            data_str = decoded_line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if chunk.get("error"):
                                call = recover_tool_call(chunk["error"])
                                if call:
                                    logger.info("tool_call_recovered", model=model, call=call[:80])
                                    yield call
                                    break
                                raise RuntimeError(f"stream error: {chunk['error']}")
                            # Streams end with a usage-only chunk (no "choices"); indexing it used to raise
                            # KeyError, abandon a finished answer and re-run it on a second model (2× API calls)
                            choices = chunk.get("choices") or []
                            content = (choices[0].get("delta") or {}).get("content", "") if choices else ""
                            if content:
                                yield content
                finally:
                    resp.close()
                    await session.close()

            return stream_generator()
        except (aiohttp.ClientError, asyncio.TimeoutError) as e:
            logger.warning("groq_stream_fast_timeout_or_offline", model=model, error=str(e))
            if session and not session.closed:
                await session.close()
            return None
        except Exception as e:
            logger.warning("groq_stream_exception", model=model, error=str(e))
            if session and not session.closed:
                await session.close()
            return None

    async def _attempt_lm_studio_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int) -> str | None:
        """Attempt to get a completion from LM Studio."""
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(f"{self.lm_studio_url}/chat/completions", json=payload, timeout=1200) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return data["choices"][0]["message"]["content"]
                    else:
                        logger.warning("lm_studio_error", model=model, status=resp.status)
        except Exception as e:
            logger.warning("lm_studio_exception", model=model, error=str(e))
        return None

    async def _attempt_lm_studio_stream_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int) -> AsyncIterator[str] | None:
        """Attempt to get a streaming completion from LM Studio."""
        payload = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True
        }
        try:
            session = aiohttp.ClientSession()
            resp = await session.post(f"{self.lm_studio_url}/chat/completions", json=payload, timeout=1200)
            
            if resp.status != 200:
                logger.warning("lm_studio_stream_error", model=model, status=resp.status)
                resp.close()
                await session.close()
                return None

            async def stream_generator():
                try:
                    async for line in resp.content:
                        if not line:
                            continue
                        decoded_line = line.decode('utf-8').strip()
                        if decoded_line.startswith("data: "):
                            data_str = decoded_line[6:]
                            if data_str == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data_str)
                            except json.JSONDecodeError:
                                continue
                            if chunk.get("error"):
                                raise RuntimeError(f"stream error: {chunk['error']}")
                            # Streams end with a usage-only chunk (no "choices"); indexing it used to raise
                            # KeyError, abandon a finished answer and re-run it on a second model (2× API calls)
                            choices = chunk.get("choices") or []
                            content = (choices[0].get("delta") or {}).get("content", "") if choices else ""
                            if content:
                                yield content
                finally:
                    resp.close()
                    await session.close()
                    
            return stream_generator()
        except Exception as e:
            logger.warning("lm_studio_stream_exception", model=model, error=str(e))
            if 'session' in locals() and not session.closed:
                await session.close()
            return None

    async def _attempt_native_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int) -> str | None:
        """Attempt native llama.cpp inference."""
        from core.model_manager import model_manager
        
        # Ensure model is loaded natively
        loaded = await model_manager.ensure_model(model)
        if not loaded or model_manager.llm is None:
            return None
            
        try:
            def infer():
                return model_manager.llm.create_chat_completion(
                    messages=self._fit_context(messages, settings.LOCAL_CONTEXT),
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=False
                )
            resp = await asyncio.to_thread(infer)
            return resp["choices"][0]["message"]["content"]
        except Exception as e:
            logger.warning("native_inference_failed", model=model, error=str(e))
        return None

    async def _attempt_native_stream_inference(self, messages: list[dict[str, str]], model: str, temperature: float, max_tokens: int) -> AsyncIterator[str] | None:
        """Attempt native llama.cpp streaming inference."""
        from core.model_manager import model_manager
        
        loaded = await model_manager.ensure_model(model)
        if not loaded or model_manager.llm is None:
            return None
            
        try:
            def infer_stream():
                return model_manager.llm.create_chat_completion(
                    messages=self._fit_context(messages, settings.LOCAL_CONTEXT),
                    temperature=temperature,
                    max_tokens=max_tokens,
                    stream=True
                )
            
            gen = await asyncio.to_thread(infer_stream)
            
            def safe_next(g):
                try:
                    return next(g)
                except StopIteration:
                    return None
                    
            async def stream_generator():
                while True:
                    chunk = await asyncio.to_thread(safe_next, gen)
                    if chunk is None:
                        break
                    delta = chunk["choices"][0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        yield content
            return stream_generator()
        except Exception as e:
            logger.warning("native_stream_inference_failed", model=model, error=str(e))
        return None

    def _steps(self, messages: list[dict] | None = None) -> list[str]:
        """Best cloud model for this request first, then the others, then (if all were rate-limited) a short
        wait and the cloud again, then local models."""
        groq = [s for s in self.fallback_chain if self._is_groq_step(s)]
        extra = [f"@{n}" for n in providers.active()]
        user = next((m["content"] for m in reversed(messages or []) if m["role"] == "user"), "")
        size = sum(estimate_tokens(m["content"]) for m in messages or [])
        if extra and (size > settings.GROQ_TPM * 0.7 or ("@gemini" in extra and re.search(r"[\u0D00-\u0D7F]", user))):
            # Groq would have to clip a request this long; Gemini writes the better Malayalam
            cloud = sorted(extra, key=lambda s: s != "@gemini") + groq
        else:
            # The model chosen for this request, then the other providers, then Groq's smaller models
            cloud = groq[:1] + extra + groq[1:]
        local = [s for s in self.fallback_chain if not self._is_groq_step(s) and "/" not in s and s != "groq_primary"]
        return cloud + ["wait_for_cloud"] + cloud + local

    def _is_groq_step(self, step: str) -> bool:
        if step.startswith("@"):
            return True
        if not self.groq_api_key or not self.groq_api_key.strip():
            return False
        return (
            step.startswith("groq")
            or "/" in step
            or step in [
                "qwen/qwen3.6-27b",
                "openai/gpt-oss-120b",
                "openai/gpt-oss-20b",
                "groq/compound",
                "groq/compound-mini",
            ]
        )

    def _resolve_model_for_step(self, step: str, target_model: str) -> str | None:
        """Resolve the specific model ID for a given fallback step."""
        if step.startswith("@"):
            return step
        if step == "groq_primary":
            valid_groq = [
                "openai/gpt-oss-20b", "openai/gpt-oss-120b", "groq/compound",
                "groq/compound-mini", "qwen/qwen3.6-27b", "qwen/qwen3.8-27b"
            ]
            if target_model in valid_groq:
                return target_model
            return settings.GROQ_MODEL_CODING if ("code" in target_model.lower() or "coding" in target_model.lower()) else settings.GROQ_MODEL_CONVERSATION
        elif step == "groq_secondary":
            primary = self._resolve_model_for_step("groq_primary", target_model)
            return settings.GROQ_MODEL_ROUTER if primary != settings.GROQ_MODEL_ROUTER else settings.GROQ_MODEL_CONVERSATION
        elif self._is_groq_step(step):
            return step
        # Local steps use whatever core/local_runtime.py loaded (it picks a model that fits in memory)
        from core.local_runtime import local_runtime
        if step.startswith("lm_studio") and local_runtime.engine == "lmstudio":
            return local_runtime.model if step == "lm_studio_primary" else None
        if step.startswith("native") and local_runtime.engine == "native":
            return local_runtime.model if step == "native_conversation" else None
        if step == "lm_studio_primary":
            return target_model
        elif step == "lm_studio_conversation":
            return settings.MODEL_CONVERSATION
        elif step == "lm_studio_coding":
            return settings.MODEL_CODING
        elif step == "native_conversation":
            return settings.MODEL_CONVERSATION
        elif step == "native_coding":
            return settings.MODEL_CODING
        return None

    @staticmethod
    def _offline() -> bool:
        from core.sentinel import sentinel
        return not sentinel.online

    async def _after_cloud_failed(self) -> None:
        """Every cloud layer failed: if the internet is actually down, switch to local now, not at the next check."""
        from core.sentinel import sentinel, _online
        if sentinel.online and not await asyncio.to_thread(_online, 1.5):
            await sentinel.set_online(False)

    @staticmethod
    def _fit_context(messages: list[dict], n_ctx: int) -> list[dict]:
        """Drop the oldest history so the prompt fits a local model's context (≈3.5 chars per token)."""
        budget = int(n_ctx * 0.7 * 3.5)
        system, rest = messages[:1], list(messages[1:])
        if system and len(system[0]["content"]) > budget // 2:
            system = [{**system[0], "content": system[0]["content"][: budget // 2]}]
        used = sum(len(m["content"]) for m in system)
        kept: list[dict] = []
        for m in reversed(rest):
            if used + len(m["content"]) > budget and kept:
                break
            kept.insert(0, m)
            used += len(m["content"])
        return system + kept

    async def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 512,
        reasoning_effort: str | None = None,
    ) -> str:
        """Send a non-streaming chat completion request with 12-step fallback.

        reasoning_effort ("low" | "medium" | "high") is forwarded to Groq gpt-oss models only.
        """
        target_model = model or settings.DEFAULT_MODEL
        lm_studio_alive: bool | None = None   # checked only when a local step is reached
        cloud_tried = local_checked = False
        tried: set[str] = set()

        for step in self._steps(messages):
            if step == "wait_for_cloud":
                if self.has_cloud and not self._offline() and await self._wait_for_cloud():
                    tried.clear()
                continue
            logger.info("attempting_inference", step=step)
            
            if step == "local_echo_agent":
                return "System Offline: All local and remote AI models are currently unavailable. No internet connection, and no local model could be loaded — check that a GGUF model is in ~/.lmstudio/models."
                
            resolved_model = self._resolve_model_for_step(step, target_model)
            if not resolved_model:
                continue

            result = None
            if self._is_groq_step(step):
                if self._offline() or resolved_model in tried or self._cooling(resolved_model):
                    continue   # offline, already failed for this request, or rate-limited
                cloud_tried = True
                tried.add(resolved_model)
                result = await self._attempt_groq_inference(messages, resolved_model, temperature, max_tokens, reasoning_effort)
            elif cloud_tried and not local_checked:
                local_checked = True
                await self._after_cloud_failed()
            if result is None and step.startswith("lm_studio"):
                if lm_studio_alive is None:
                    lm_studio_alive = await self._check_lm_studio()
                if lm_studio_alive:
                    result = await self._attempt_lm_studio_inference(messages, resolved_model, temperature, max_tokens)
            elif step.startswith("native"):
                result = await self._attempt_native_inference(messages, resolved_model, temperature, max_tokens)
                
            if result is not None:
                # Strip internal reasoning / think tags if any exist
                clean_result = re.sub(r'<think>.*?</think>', '', result, flags=re.DOTALL).strip()
                logger.info("inference_successful", step=step, model=resolved_model)
                return clean_result or result
                
        return "Error: All 12 fallback layers failed."

    async def chat_stream(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 512,
        reasoning_effort: str | None = None,
    ) -> AsyncIterator[str]:
        """Send a streaming chat completion request with 12-step fallback.

        reasoning_effort ("low" | "medium" | "high") is forwarded to Groq gpt-oss models only.
        """
        target_model = model or settings.DEFAULT_MODEL
        lm_studio_alive: bool | None = None   # checked only when a local step is reached
        cloud_tried = local_checked = False
        tried: set[str] = set()

        for step in self._steps(messages):
            if step == "wait_for_cloud":
                if self.has_cloud and not self._offline() and await self._wait_for_cloud():
                    tried.clear()
                continue
            logger.info("attempting_stream_inference", step=step)
            
            if step == "local_echo_agent":
                yield "System Offline: All local and remote AI models are currently unavailable. No internet connection, and no local model could be loaded — check that a GGUF model is in ~/.lmstudio/models."
                return
                
            resolved_model = self._resolve_model_for_step(step, target_model)
            if not resolved_model:
                continue

            generator = None
            if self._is_groq_step(step):
                if self._offline() or resolved_model in tried or self._cooling(resolved_model):
                    continue   # offline, already failed for this request, or rate-limited
                cloud_tried = True
                tried.add(resolved_model)
                generator = await self._attempt_groq_stream_inference(messages, resolved_model, temperature, max_tokens, reasoning_effort)
            elif cloud_tried and not local_checked:
                local_checked = True
                await self._after_cloud_failed()
            if generator is None and step.startswith("lm_studio"):
                if lm_studio_alive is None:
                    lm_studio_alive = await self._check_lm_studio()
                if lm_studio_alive:
                    generator = await self._attempt_lm_studio_stream_inference(messages, resolved_model, temperature, max_tokens)
            elif step.startswith("native"):
                generator = await self._attempt_native_stream_inference(messages, resolved_model, temperature, max_tokens)
                
            if generator is not None:
                has_yielded = False
                in_think = False
                try:
                    async for chunk in generator:
                        # Clean out thinking blocks on the fly if model emits <think>
                        if "<think>" in chunk:
                            in_think = True
                        if in_think:
                            if "</think>" in chunk:
                                in_think = False
                                chunk = chunk.split("</think>", 1)[1]
                            else:
                                continue
                        if chunk:
                            has_yielded = True
                            yield chunk
                    if has_yielded:
                        logger.info("stream_inference_successful", step=step, model=resolved_model)
                        return
                except Exception as e:
                    logger.warning("stream_interrupted_during_yield", step=step, error=str(e))
                    if has_yielded:
                        # Part of the answer is already on screen / being spoken: appending a second model's
                        # full answer after it would duplicate the reply
                        return
                # If we yielded nothing, maybe it failed immediately, try next step
                
        yield "Error: All 12 fallback layers failed."

    async def embed(self, texts: list[str], model: str | None = None) -> list[list[float]]:
        """Generate embeddings using LM Studio."""
        target_model = model or settings.MODEL_EMBEDDINGS
        payload = {
            "model": target_model,
            "input": texts
        }
        
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(f"{self.lm_studio_url}/embeddings", json=payload, timeout=60) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        return [item["embedding"] for item in data.get("data", [])]
                    else:
                        logger.error("lm_studio_embed_error", status=resp.status)
                        return []
        except Exception as e:
            logger.error("embed_failed", error=str(e))
            return []

    async def analyze_image(self, image_path: str, prompt: str, model: str | None = None,
                            max_tokens: int = 512) -> str:
        """Analyze an image using a Vision LLM (primarily Groq, falling back to LM Studio)."""
        import base64
        import os
        
        if not os.path.exists(image_path):
            return f"Error: Image file not found at {image_path}"
            
        try:
            with open(image_path, "rb") as image_file:
                base64_image = base64.b64encode(image_file.read()).decode("utf-8")
        except Exception as e:
            return f"Error reading image file: {str(e)}"
            
        ext = os.path.splitext(image_path)[1].lower().replace(".", "")
        if ext not in ["png", "jpeg", "jpg", "webp"]:
            ext = "jpeg"
        if ext == "jpg":
            ext = "jpeg"
            
        mime_type = f"image/{ext}"
        
        # 1. Attempt Groq Vision — first configured vision model that answers
        others = [f"@{n}" for n in providers.vision()]
        for groq_model in ([model] if model else settings.GROQ_MODELS_VISION + others):
            url, key, model_id = self._endpoint(groq_model)
            if not key:
                continue
            logger.info("attempting_groq_vision", model=groq_model)
            payload = {
                "model": model_id,
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {"type": "text", "text": prompt},
                            {
                                "type": "image_url",
                                "image_url": {
                                    "url": f"data:{mime_type};base64,{base64_image}"
                                }
                            }
                        ]
                    }
                ],
                "max_tokens": max_tokens
            }
            headers = {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json"
            }
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.post(f"{url}/chat/completions", json=payload, headers=headers, timeout=25) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            logger.info("groq_vision_successful")
                            return data["choices"][0]["message"]["content"]
                        else:
                            logger.warning("groq_vision_failed", status=resp.status)
            except Exception as e:
                logger.warning("groq_vision_exception", error=str(e))
                
        # 2. Fallback to LM Studio
        lm_studio_model = settings.MODEL_VISION
        logger.info("attempting_lm_studio_vision", model=lm_studio_model)
        payload = {
            "model": lm_studio_model,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {
                                "url": f"data:{mime_type};base64,{base64_image}"
                            }
                        }
                    ]
                }
            ],
            "max_tokens": 512
        }
        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(f"{self.lm_studio_url}/chat/completions", json=payload, timeout=60) as resp:
                    if resp.status == 200:
                        data = await resp.json()
                        logger.info("lm_studio_vision_successful")
                        return data["choices"][0]["message"]["content"]
                    else:
                        logger.warning("lm_studio_vision_failed", status=resp.status)
        except Exception as e:
            logger.warning("lm_studio_vision_exception", error=str(e))
            
        return "Error: Both Groq and LM Studio Vision models failed to analyze the image."


# Singleton instance
lm_client = LocalLLMClient()
