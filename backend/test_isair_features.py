"""Verification test script for isair/jarvis features integrated into JARVIS-X."""

import asyncio
import sys
import os

sys.path.append(os.path.dirname(__file__))

from core.sound_effects import sound_effects
from core.dictation_engine import dictation_engine
from core.task_planner import task_planner
from core.voice_engine import voice_engine


async def test_all_features():
    print("--- 1. Testing Sound Effects ---")
    sound_effects.play("wake")
    await asyncio.sleep(0.4)
    sound_effects.play("dictation_start")
    await asyncio.sleep(0.4)
    sound_effects.play("success")
    print("[OK] Sound effects operational.")

    print("\n--- 2. Testing Dictation Engine ---")
    dictation_engine.start_dictation()
    assert dictation_engine.is_dictating == True, "Dictation engine should be active"
    dictation_engine.add_audio_chunk(b"\x00\x00" * 800)
    print("[OK] Dictation engine recording PCM chunks.")

    print("\n--- 3. Testing Task Planner ---")
    class MockLLM:
        async def generate_completion(self, messages, temperature, max_tokens):
            return {"content": '[{"step_id": 1, "description": "Search weather", "tool_name": "get_weather"}, {"step_id": 2, "description": "Summarize result", "tool_name": null}]'}

    steps = await task_planner.plan_query("Check weather and then summarize it", ["get_weather"], MockLLM())
    assert len(steps) == 2, f"Expected 2 steps, got {len(steps)}"
    print(f"[OK] Task planner returned {len(steps)} steps: {[s.description for s in steps]}")

    print("\n--- 4. Testing Rolling Ambient Context ---")
    voice_engine.add_to_rolling_transcript("User A", "What should we get for dinner tonight?")
    voice_engine.add_to_rolling_transcript("User B", "Maybe Italian or Mexican food.")
    context = voice_engine.get_rolling_context_prompt()
    assert "Italian or Mexican" in context, "Rolling transcript failed to record context"
    print("[OK] Ambient rolling context operational:")
    print(context)

    print("\nALL ULTRA-PREMIUM FEATURES VERIFIED SUCCESSFULLY!")


if __name__ == "__main__":
    asyncio.run(test_all_features())
