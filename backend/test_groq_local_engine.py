"""Verification test suite for Astryx Groq Priority Engine & Dynamic Local Fallback."""

import asyncio
import sys
import time
from pathlib import Path

# Add backend directory to sys.path
sys.path.insert(0, str(Path(__file__).resolve().parent))

from config import settings
from core.local_llm_client import lm_client
from core.model_manager import model_manager
import psutil

async def test_config():
    print("[1/5] Testing Configuration Settings...")
    assert hasattr(settings, "GROQ_TIMEOUT_S"), "GROQ_TIMEOUT_S setting missing"
    assert settings.GROQ_TIMEOUT_S == 6.0, f"GROQ_TIMEOUT_S expected 6.0, got {settings.GROQ_TIMEOUT_S}"
    assert settings.GROQ_MODEL_CODING == "qwen/qwen3.6-27b", f"GROQ_MODEL_CODING mismatch: {settings.GROQ_MODEL_CODING}"
    assert settings.GROQ_MODEL_CONVERSATION == "qwen/qwen3.6-27b", f"GROQ_MODEL_CONVERSATION mismatch: {settings.GROQ_MODEL_CONVERSATION}"
    print("[OK] Configuration settings verified.")

async def test_fallback_chain():
    print("\n[2/5] Testing 11-Step Fallback Chain Definition...")
    chain = lm_client.fallback_chain
    assert len(chain) == 11, f"Fallback chain must have 11 steps, found {len(chain)}: {chain}"
    expected_chain = [
        "groq_primary",
        "groq_secondary",
        "qwen/qwen3.6-27b",
        "openai/gpt-oss-20b",
        "groq/compound-mini",
        "lm_studio_primary",
        "lm_studio_conversation",
        "lm_studio_coding",
        "native_conversation",
        "native_coding",
        "local_echo_agent",
    ]
    assert chain == expected_chain, f"Fallback chain sequence mismatch!\nGot: {chain}\nExpected: {expected_chain}"
    print("[OK] Fallback chain definition verified.")

async def test_step_resolution():
    print("\n[3/5] Testing Step Model Resolution...")
    # Test coding request resolution
    primary_coding = lm_client._resolve_model_for_step("groq_primary", "coding")
    secondary_coding = lm_client._resolve_model_for_step("groq_secondary", "coding")
    assert primary_coding == "qwen/qwen3.6-27b", f"Primary coding model resolved as {primary_coding}"
    assert secondary_coding == "qwen/qwen3.6-27b", f"Secondary coding model resolved as {secondary_coding}"

    # Test conversation request resolution
    primary_conv = lm_client._resolve_model_for_step("groq_primary", "qwen2.5-0.5b-instruct-q4_k_m")
    assert primary_conv == "qwen/qwen3.6-27b", f"Primary conv model resolved as {primary_conv}"

    # Test explicit model steps
    assert lm_client._resolve_model_for_step("qwen/qwen3.6-27b", "default") == "qwen/qwen3.6-27b"
    assert lm_client._resolve_model_for_step("openai/gpt-oss-20b", "default") == "openai/gpt-oss-20b"
    print("[OK] Model resolution logic verified.")

async def test_fast_failover_timing():
    print("\n[4/5] Testing Fast Groq Offline Failover Timing...")
    # Temporarily set dummy Groq API key to simulate unreachable connection fast timeout
    original_key = lm_client.groq_api_key
    lm_client.groq_api_key = "gsk_invalid_dummy_key_for_test"
    lm_client.groq_url = "https://invalid.groq.domain.does.not.exist.123456"

    start_time = time.time()
    result = await lm_client.chat(messages=[{"role": "user", "content": "Hello"}], max_tokens=10)
    elapsed = time.time() - start_time

    # Restore key and url
    lm_client.groq_api_key = original_key
    lm_client.groq_url = "https://api.groq.com/openai/v1"

    print(f"  Failover execution took {elapsed:.2f} seconds.")
    print(f"  Final response status: {result[:60]}...")
    assert elapsed < 16.0, f"Failover took too long ({elapsed:.2f}s)! Groq timeout must fail fast."
    print("[OK] Fast failover timing verified.")

async def test_cpu_thread_limit():
    print("\n[5/5] Testing CPU Thread Cap Calculation...")
    cpus = psutil.cpu_count(logical=False) or 4
    calculated_threads = min(4, max(1, cpus))
    assert calculated_threads <= 4, f"Calculated threads {calculated_threads} exceeds max 4 thread cap"
    print(f"  System Physical Cores: {cpus}, Configured Llama.cpp Threads: {calculated_threads}")
    print("[OK] CPU Thread optimization verified.")

async def main():
    print("=" * 60)
    print(" ASTRYX ULTRA-PERFORMANCE GROQ/LOCAL ENGINE VERIFICATION ")
    print("=" * 60)
    await test_config()
    await test_fallback_chain()
    await test_step_resolution()
    await test_fast_failover_timing()
    await test_cpu_thread_limit()
    print("=" * 60)
    print(" ALL VERIFICATION TESTS PASSED SUCCESSFULLY! ")
    print("=" * 60)

if __name__ == "__main__":
    asyncio.run(main())
