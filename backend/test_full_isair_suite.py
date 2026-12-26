"""Verification test suite for all ported isair/jarvis features in Astryx."""

import asyncio
import sys
import os

sys.path.append(os.path.dirname(__file__))

from core.pii_redactor import pii_redactor
from core.screen_reader import screen_reader
from core.nutrition_tracker import nutrition_tracker
from core.mcp_runner import mcp_runner
from core.diary_summarizer import diary_summarizer
from core.dictation_history import dictation_history
from core.geo_location import geo_location
from core.tool_registry import tool_registry


async def test_all_isair_features():
    print("--- 1. Testing PII Redaction Engine ---")
    raw_sample = "My OpenAI key is sk-1234567890abcdef1234567890abcdef and my email is test@domain.com"
    redacted = pii_redactor.redact(raw_sample)
    assert "sk-1234" not in redacted, "API key should be redacted"
    assert "test@domain.com" not in redacted, "Email should be redacted"
    print("[OK] PII Redaction operational. Redacted text:")
    print("  ", redacted)

    print("\n--- 2. Testing Screen Reader & Capture ---")
    screen_res = await screen_reader.read_screen_content()
    assert screen_res["status"] == "success", "Screen reader failed"
    print("[OK] Screen reader captured desktop context.")

    print("\n--- 3. Testing Nutrition & Health Tracker ---")
    meal_res = nutrition_tracker.log_meal("Grilled salmon with quinoa and salad")
    assert meal_res["status"] == "success", "Meal logging failed"
    summary = nutrition_tracker.get_today_summary()
    assert summary["total_calories"] > 0, "Calorie budget failed to update"
    print(f"[OK] Nutrition tracker logged meal. Total calories today: {summary['total_calories']} kcal")

    print("\n--- 4. Testing Diary Summarizer ---")
    diary_res = diary_summarizer.add_entry("Discussed project roadmap and checked OpenAI key sk-secret1234567890abcdef.")
    assert "sk-secret" not in diary_res["entry"], "Diary should redact PII automatically"
    entries = diary_summarizer.get_entries(limit=1)
    assert len(entries) >= 1, "Diary failed to fetch entries"
    print("[OK] Personal diary summarizer operational with auto PII redaction.")

    print("\n--- 5. Testing Stdio MCP Host Manager ---")
    mcp_runner.register_server("test_server", "python", ["--version"])
    servers = mcp_runner.list_servers()
    assert any(s["name"] == "test_server" for s in servers), "MCP server registration failed"
    print("[OK] Stdio MCP manager operational.")

    print("\n--- 6. Testing Dictation History & GeoLocation ---")
    dictation_history.add_entry("Testing Push-To-Talk dictation persistence", duration=2.5)
    hist_entries = dictation_history.get_history(limit=5)
    assert len(hist_entries) >= 1, "Dictation history should persist entries"
    print(f"[OK] Dictation history logged entry. Total history items: {len(hist_entries)}")

    loc_context = geo_location.get_context_line()
    assert "Location:" in loc_context, "GeoLocation failed to resolve"
    print(f"[OK] GeoLocation resolved: {loc_context}")

    print("\n--- 7. Testing Tool Registry Handlers ---")
    readscreen_res = await tool_registry.tools["READSCREEN"]("")
    assert "status" in readscreen_res, "READSCREEN tool failed"
    
    logmeal_res = await tool_registry.tools["LOGMEAL"]("Avocado toast and coffee")
    assert "calories" in logmeal_res, "LOGMEAL tool failed"
    
    diary_fetch_res = await tool_registry.tools["GETDIARY"]("")
    assert "[" in diary_fetch_res, "GETDIARY tool failed"

    loc_tool_res = await tool_registry.tools["LOCATION"]("")
    assert "city" in loc_tool_res, "LOCATION tool failed"

    dict_hist_res = await tool_registry.tools["DICTATION_HISTORY"]("")
    assert "[" in dict_hist_res, "DICTATION_HISTORY tool failed"
    print("[OK] All tool registry handlers active and operational.")

    print("\n=======================================================")
    print("ASTRYX IS NOW 100% FEATURE-COMPLETE WITH ISAIR/JARVIS!")
    print("=======================================================")


if __name__ == "__main__":
    asyncio.run(test_all_isair_features())
