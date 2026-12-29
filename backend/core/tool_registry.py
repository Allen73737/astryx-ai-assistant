"""Tool Registry for routing intent to specific functions."""

from __future__ import annotations

import re
import json
from typing import Callable, Awaitable, Any
import structlog
from agents.automation import automation
from core.calculator import calculate
from core.tool_catalog import tool_help

logger = structlog.get_logger(__name__)

# Generation / recording tools legitimately run for minutes; everything else should answer quickly.
_SLOW_TOOLS = {"PPT", "PPT_MERGE", "MEETING", "RESEARCH", "DEBATE", "AGENT", "AGENTFORGE", "NEWSLETTER",
               "IMAGEN", "DASH", "SPEEDTEST", "RECORD", "PROTOCOL", "DELEGATE", "TRENDS", "PREDICT", "IDE",
               "ANTIGRAVITY", "WEBAGENT", "HOME", "MCP", "DESKTOP", "LEARN", "SKILL", "PHONE"}


def _spelling_key(text: str) -> str:
    """Same text, whichever way it was encoded: Malayalam chillu letters exist as one character or as three."""
    for old, new in (("ന്\u200d", "ൻ"), ("ര്\u200d", "ർ"), ("ല്\u200d", "ൽ"), ("ള്\u200d", "ൾ"), ("ണ്\u200d", "ൺ")):
        text = text.replace(old, new)
    return re.sub(r"[\s\u200b-\u200d]+", " ", text).strip().lower()


# A confused model can write dozens of calls in one reply; the rest wait until it has seen these results
MAX_CALLS_PER_REPLY = 8
_ADDS_RECORDS = {"ROUTINE", "TODO", "CALENDAR", "MAIL", "NOTES", "MEMORY", "FINANCE", "HEALTH", "JOB", "TRIGGER", "UNDO"}


def _tool_timeout(tag: str) -> int:
    return 600 if tag in _SLOW_TOOLS else 120


class ToolRegistry:
    def __init__(self):
        self.tools = {
            "CMD": automation.execute_command,
            "WEB": automation.open_url,
            "FILE": self._handle_file_write,
            "FILEMANAGE": self._handle_filemanage,
            "NEWS": self._handle_news,
            "PYTHON": automation.execute_python,
            "SANDBOX": automation.execute_sandbox,
            "SEARCH": automation.search_web,
            "DELEGATE": self._handle_delegate,
            "SYSTEM": self._handle_system,
            "VISION": self._handle_vision,
            "MEMORY": self._handle_memory,
            "WEATHER": self._handle_weather,
            "GHOST": self._handle_ghost,
            "MARKET": automation.fetch_market_data,
            "COMPILER": self._handle_compiler,
            "CHART": automation.generate_chart,
            "SCRAPE": automation.deep_scrape,
            "CLIPBOARD": self._handle_clipboard,
            "TRANSLATE": self._handle_translate,
            "CALENDAR": self._handle_calendar,
            "MAIL": self._handle_mail,
            "NETWORK": self._handle_network,
            "INDEX": self._handle_files,   # old name: now the full-text file index
            "DEBUG": self._handle_debug,
            "CAMERA": self._handle_camera,
            "YOUTUBE": self._handle_youtube,
            "PDF": self._handle_pdf,
            "BLUETOOTH": self._handle_bluetooth,
            "RECORD": self._handle_record,
            "SPEEDTEST": self._handle_speedtest,
            "TASKMGR": self._handle_taskmgr,
            "ALARM": self._handle_alarm,
            "DICTATE": self._handle_dictate,
            "CRYPTO": self._handle_crypto,
            "FACERECOG": self._handle_facerecog,
            "SPOTIFY": self._handle_spotify,
            "SMS": self._handle_sms,
            "ROUTER": self._handle_router,
            "SELFDESTRUCT": self._handle_selfdestruct,
            "WINDOWS": automation.list_windows,
            "GIT": self._handle_git,
            "DOCKER": self._handle_docker,
            "RESEARCH": self._handle_research,
            "TODO": self._handle_todo,
            "NOTES": self._handle_notes,
            "IOT": self._handle_iot,
            "FINANCE": self._handle_finance,
            "HEALTH": self._handle_health,
            "AGENT": self._handle_agent,
            "AVATAR": self._handle_avatar,
            "ROBOTICS": self._handle_robotics,
            "PROACTIVE": self._handle_proactive,
            "PPT": self._handle_ppt,
            "TRENDS": self._handle_trends,
            "ANALYST": self._handle_analyst,
            "REVIEW": self._handle_review,
            "DASH": self._handle_dash,
            "DEBATE": self._handle_debate,
            "MEETING": self._handle_meeting,
            "WORKFLOW": self._handle_workflow,
            "KNOWLEDGE": self._handle_knowledge,
            "IMAGEN": self._handle_imagen,
            "NEWSLETTER": self._handle_newsletter,
            "PREDICT": self._handle_predict,
            "WEATHERLAB": self._handle_weather_lab,
            "STOCKS": self._handle_stocks,
            "PARTICLES": self._handle_particles,
            "AGENTFORGE": self._handle_agent_forge,
            "PPT_MERGE": self._handle_ppt_merge,
            "IDE": self._handle_ide,
            "ANTIGRAVITY": self._handle_ide,
            "READSCREEN": self._handle_readscreen,
            "LOGMEAL": self._handle_logmeal,
            "GETDIARY": self._handle_getdiary,
            "REDACT": self._handle_redact,
            "MCP": self._handle_mcp,
            "LOCATION": self._handle_location,
            "DICTATION_HISTORY": self._handle_dictation_history,
            "BRIEFING": self._handle_briefing,
            "ROUTINE": self._handle_routine,
            "SCREEN": self._handle_screen,
            "PROTOCOL": self._handle_protocol,
            "SENTINEL": self._handle_sentinel,
            "BROWSE": self._handle_browse,
            "APP": self._handle_app,
            "WEBAGENT": self._handle_webagent,
            "JOB": self._handle_job,
            "FILES": self._handle_files,
            "ACTIVITY": self._handle_activity,
            "HISTORY": self._handle_history,
            "HOME": self._handle_home,
            "TOOLHELP": tool_help,
            "CALC": calculate,
            "DESKTOP": self._handle_desktop,
            "LEARN": self._handle_learn,
            "SKILL": self._handle_skill,
            "TRIGGER": self._handle_trigger,
            "UNDO": self._handle_undo,
            "PHONE": self._handle_phone,
        }

    async def _handle_desktop(self, data: str) -> str:
        from core.desktop_agent import desktop_agent
        return await desktop_agent.handle_command(data)

    async def _handle_learn(self, data: str) -> str:
        from core.macros import macros
        return await macros.handle_command(data)

    async def _handle_skill(self, data: str) -> str:
        from core.skill_forge import skill_forge
        return await skill_forge.handle_command(data)

    async def _handle_trigger(self, data: str) -> str:
        from core.triggers import triggers
        return await triggers.handle_command(data)

    async def _handle_undo(self, data: str) -> str:
        from core.undo import undo
        return await undo.handle_command(data)

    async def _handle_phone(self, data: str) -> str:
        from core.phone_link import phone_link
        return await phone_link.handle_command(data)

    async def _handle_webagent(self, data: str) -> str:
        from core.browser_agent import browser_agent
        return await browser_agent.handle_command(data)

    async def _handle_job(self, data: str) -> str:
        from core.jobs import jobs
        return await jobs.handle_command(data)

    async def _handle_files(self, data: str) -> str:
        from core.file_index import file_index
        return await file_index.handle_command(data)

    async def _handle_activity(self, data: str) -> str:
        from core.activity_log import activity_log
        return await activity_log.handle_command(data)

    async def _handle_history(self, data: str) -> str:
        from core.conversation_store import conversation_store
        import asyncio
        return await asyncio.to_thread(conversation_store.handle_command, data)

    async def _handle_home(self, data: str) -> str:
        from core.home_assistant import home_assistant
        return await home_assistant.handle_command(data)

    async def _handle_browse(self, data: str) -> str:
        from core.browser_bridge import browser_bridge
        return await browser_bridge.handle_command(data)

    async def _handle_app(self, data: str) -> str:
        from core.app_launcher import app_launcher
        return await app_launcher.handle_command(data)

    async def _handle_protocol(self, data: str) -> str:
        from core.protocols import protocols
        return await protocols.handle_command(data)

    async def _handle_sentinel(self, data: str) -> str:
        from core.sentinel import sentinel
        return await sentinel.handle_command(data)

    async def _handle_routine(self, data: str) -> str:
        from core.routines import routines
        return await routines.handle_command(data)

    async def _handle_screen(self, data: str) -> str:
        from api.websockets import ws_manager
        await ws_manager.broadcast_typed("capture_screen_request", {"question": data.strip()})
        return "Capturing the user's screen now; the analysis will be shown and spoken separately. Just say you're taking a look."

    async def _handle_briefing(self, data: str) -> str:
        from core.personal_curator import personal_curator
        return await personal_curator.handle_command(data)
        
    async def _handle_file_write(self, data: str) -> str:
        # Expected format: "path|content"
        parts = data.split("|", 1)
        if len(parts) == 2:
            from core.undo import real_path
            return await automation.write_file(real_path(parts[0]), parts[1])
        return "Invalid file write format. Expected path|content"

    async def _handle_filemanage(self, data: str) -> str:
        # Expected format: "action|arg1|arg2..."
        parts = [p.strip() for p in data.split("|")]
        if not parts or not parts[0]:
            return "Invalid FILEMANAGE format. Expected action|arg1|arg2..."
        
        action = parts[0].lower()
        from core.undo import real_path
        n_paths = 1 if action == "find" else 2      # "~", %VARS% and quotes work in paths
        parts[1:1 + n_paths] = [real_path(p) for p in parts[1:1 + n_paths] if p]
        if action == "find":
            if len(parts) >= 3:
                return await automation.find_file(parts[1], parts[2])
            return "Invalid find format. Expected FILEMANAGE: find|directory|pattern"
        elif action == "copy":
            if len(parts) >= 3:
                return await automation.copy_file(parts[1], parts[2])
            return "Invalid copy format. Expected FILEMANAGE: copy|source|destination"
        elif action == "move":
            if len(parts) >= 3:
                return await automation.move_file(parts[1], parts[2])
            return "Invalid move format. Expected FILEMANAGE: move|source|destination"
        elif action == "delete":
            if len(parts) >= 2:
                return await automation.delete_file(parts[1])
            return "Invalid delete format. Expected FILEMANAGE: delete|path"
        elif action == "zip":
            if len(parts) >= 3:
                return await automation.zip_files(parts[1], parts[2])
            return "Invalid zip format. Expected FILEMANAGE: zip|source_dir|zip_path"
        elif action == "unzip":
            if len(parts) >= 3:
                return await automation.extract_zip(parts[1], parts[2])
            return "Invalid unzip format. Expected FILEMANAGE: unzip|zip_path|extract_dir"
        
        return f"Unknown FILEMANAGE action: {action}"

    async def _handle_news(self, data: str) -> str:
        topic = data.strip() if data else "general"
        import asyncio
        from core.news_engine import curate_news
        # Run news curation in a background task so it doesn't block the AI response stream
        asyncio.create_task(curate_news(topic))
        return f"Compiling the latest edition of the Astryx Daily for topic: {topic}. It will appear on your display shortly."

    async def _handle_delegate(self, data: str) -> str:
        # Expected format: "ResearchAgent|Find out who won the cup"
        parts = data.split("|", 1)
        if len(parts) == 2:
            agent_role = parts[0].strip()
            task = parts[1].strip()
            logger.info("delegating_task_to_subagent", role=agent_role, task=task[:50])
            
            from core.local_llm_client import lm_client
            
            # Use the currently loaded model as the sub-agent to prevent memory crashes
            
            agent_prompt = [
                {"role": "system", "content": f"You are the ASTRYX {agent_role} Sub-Agent. Your goal is to thoroughly research or analyze the following task and return a complete, detailed report back to the Master Orchestrator."},
                {"role": "user", "content": task}
            ]
            
            full_response = ""
            async for token in lm_client.chat_stream(agent_prompt):
                full_response += token
                
            return f"[{agent_role} Report]:\n{full_response}"
            
        return "Invalid DELEGATE format. Expected AgentRole|Task description"

    async def _handle_system(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.system_control(parts[0].strip(), parts[1].strip())
        return await automation.system_control(data.strip(), "")

    async def _handle_vision(self, data: str) -> str:
        return await automation.analyze_screen(data.strip())

    async def _handle_memory(self, data: str) -> str:
        from core.long_term_memory import long_term_memory
        return await long_term_memory.handle_tool(data)

    async def _handle_weather(self, data: str) -> str:
        place = data.split("|")[-1].strip()
        return await automation.get_weather("" if place.lower() in ("", "now", "today", "tomorrow", "here") else place)

    async def _handle_ghost(self, data: str) -> str:
        return await automation.ghost_control(data)

    async def _handle_clipboard(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.manage_clipboard(parts[0].strip(), parts[1].strip())
        return await automation.manage_clipboard(data.strip())

    async def _handle_translate(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.translate_text(parts[0].strip(), parts[1].strip())
        return "Invalid TRANSLATE format. Expected text|lang_code"

    async def _handle_calendar(self, data: str) -> str:
        from core.calendar_hub import calendar_hub
        return await calendar_hub.handle_command(data)

    async def _handle_mail(self, data: str) -> str:
        from core.mail_client import mail_client
        return await mail_client.handle_command(data)

    async def _handle_network(self, data: str) -> str:
        return await automation.scan_network()

    async def _handle_debug(self, data: str) -> str:
        return await automation.self_diagnostics()

    async def _handle_camera(self, data: str) -> str:
        return await automation.camera_surveillance(data.strip())

    async def _handle_youtube(self, data: str) -> str:
        return await automation.youtube_extract(data.strip())

    async def _handle_pdf(self, data: str) -> str:
        return await automation.read_pdf(data.strip())

    async def _handle_bluetooth(self, data: str) -> str:
        return await automation.scan_bluetooth()

    async def _handle_record(self, data: str) -> str:
        return await automation.screen_recording(data.strip())

    async def _handle_speedtest(self, data: str) -> str:
        return await automation.speed_test()

    async def _handle_taskmgr(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.task_manager(parts[0].strip(), parts[1].strip())
        return await automation.task_manager(data.strip())

    async def _handle_alarm(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.set_alarm(parts[0].strip(), parts[1].strip())
        return "Invalid ALARM format. Expected minutes|message"

    async def _handle_dictate(self, data: str) -> str:
        return await automation.dictation(data.strip())

    async def _handle_crypto(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.crypto_gen(parts[0].strip(), parts[1].strip())
        return await automation.crypto_gen(data.strip())

    async def _handle_facerecog(self, data: str) -> str:
        return await automation.face_recognition()

    async def _handle_spotify(self, data: str) -> str:
        return await automation.spotify_control(data.strip())

    async def _handle_sms(self, data: str) -> str:
        parts = data.split("|", 1)
        if len(parts) == 2:
            return await automation.send_sms(parts[0].strip(), parts[1].strip())
        return "Invalid SMS format. Expected number|message"

    async def _handle_router(self, data: str) -> str:
        return await automation.router_scan()

    async def _handle_selfdestruct(self, data: str) -> str:
        return await automation.self_destruct()

    async def _handle_git(self, data: str) -> str:
        parts = data.split("|", 2)
        action = parts[0].strip()
        args = parts[1].strip() if len(parts) > 1 else ""
        repo_path = parts[2].strip() if len(parts) > 2 else "c:/My_Project/Jarvis"
        return await automation.git_control(action, args, repo_path)

    async def _handle_docker(self, data: str) -> str:
        parts = data.split("|", 1)
        action = parts[0].strip()
        args = parts[1].strip() if len(parts) > 1 else ""
        return await automation.docker_control(action, args)

    async def _handle_research(self, data: str) -> str:
        return await automation.deep_research(data.strip())

    async def _handle_todo(self, data: str) -> str:
        parts = data.split("|", 1)
        action = parts[0].strip()
        task = parts[1].strip() if len(parts) > 1 else ""
        return await automation.manage_todo(action, task)

    async def _handle_notes(self, data: str) -> str:
        parts = data.split("|", 2)
        action = parts[0].strip()
        title = parts[1].strip() if len(parts) > 1 else ""
        content = parts[2].strip() if len(parts) > 2 else ""
        return await automation.manage_notes(action, title, content)

    async def _handle_iot(self, data: str) -> str:
        parts = data.split("|", 2)
        action = parts[0].strip()
        device_id = parts[1].strip() if len(parts) > 1 else ""
        value = parts[2].strip() if len(parts) > 2 else ""
        return await automation.manage_iot(action, device_id, value)

    async def _handle_finance(self, data: str) -> str:
        parts = data.split("|", 1)
        action = parts[0].strip()
        args = parts[1].strip() if len(parts) > 1 else ""
        return await automation.manage_finance(action, args)

    async def _handle_health(self, data: str) -> str:
        parts = data.split("|", 1)
        action = parts[0].strip()
        args = parts[1].strip() if len(parts) > 1 else ""
        return await automation.manage_health(action, args)

    async def _handle_agent(self, data: str) -> str:
        return await automation.run_multi_agent_collaboration(data.strip())

    async def _handle_avatar(self, data: str) -> str:
        return await automation.avatar_control(data.strip())

    async def _handle_robotics(self, data: str) -> str:
        parts = data.split("|", 2)
        device = parts[0].strip()
        action = parts[1].strip() if len(parts) > 1 else ""
        params = parts[2].strip() if len(parts) > 2 else ""
        return await automation.robotics_control(device, action, params)

    async def _handle_compiler(self, data: str) -> str:
        from core.code_explainer import handle_compiler_command
        return await handle_compiler_command(data)

    async def _handle_proactive(self, data: str) -> str:
        return await automation.get_proactive_suggestions()

    async def process_response(self, text: str, quiet: bool = False,
                               done: set[tuple[str, str]] | None = None) -> tuple[str, bool]:
        """
        `done` (one set per request) stops a repeated call from adding the same reminder or to-do twice.

        Parses LLM output for tool execution tags.
        e.g., <CMD>dir</CMD>
        Returns: (Processed output string, Whether a tool was executed)
        """
        executed_any = False
        final_text = text = self.normalize_calls(text)

        # Only real tool calls count: ignore tags the model merely mentions while reasoning
        # (<think> blocks, incl. an unclosed trailing one) or shows as examples in code fences.
        scan_text = re.sub(r"<think>.*?(?:</think>|$)", "", text, flags=re.DOTALL | re.IGNORECASE)
        scan_text = re.sub(r"```.*?(?:```|$)", "", scan_text, flags=re.DOTALL)

        # Run calls in the order the model wrote them: a later call may depend on an earlier one
        # (write a file, then open it). Models sometimes write <Routine>…</Routine>: any case is accepted.
        seen: list[tuple[str, str]] = []
        for match in self._call_pattern().finditer(scan_text):
            tag = match.group(1).upper()
            content = match.group(2).strip()
            # Do not execute if this is a documentation example in markdown or contains code fences
            if content.startswith("```") or "```" in content or "`" in content or "\n#" in content:
                continue
            executed_any = True
            if (tag, content) in seen and tag not in ("DESKTOP", "WEBAGENT"):
                continue      # the same call again; only key presses and scrolling are repeated on purpose
            if len(seen) >= MAX_CALLS_PER_REPLY:
                final_text += (f"\n\n[System Error: Only the first {MAX_CALLS_PER_REPLY} tool calls were run. "
                               "Look at their results before calling more.]")
                break
            seen.append((tag, content))
            if done is not None and tag in _ADDS_RECORDS:
                key = (tag, _spelling_key(content))
                if key in done:
                    final_text += "\n\n[System Result: Already done earlier in this request; not repeated.]"
                    continue
                done.add(key)
            final_text += await self._run_one(tag, content, quiet=quiet)

        return final_text, executed_any

    def normalize_calls(self, text: str) -> str:
        """Some models write [search]…[/search]; make it the <SEARCH>…</SEARCH> it was meant to be."""
        names = "|".join(sorted(map(re.escape, self.tools), key=len, reverse=True))
        return re.sub(rf"\[({names})\](.*?)\[/\1\]", lambda m: f"<{m[1].upper()}>{m[2]}</{m[1].upper()}>", text,
                      flags=re.DOTALL | re.IGNORECASE)

    def calls_in(self, text: str) -> tuple[tuple[str, str], ...]:
        return tuple((m.group(1).upper(), m.group(2).strip()) for m in self._call_pattern().finditer(text))

    def has_call(self, text: str) -> bool:
        return bool(self.calls_in(text))

    def without_calls(self, text: str) -> str:
        return self._call_pattern().sub("", text).strip()

    def _call_pattern(self) -> re.Pattern:
        if getattr(self, "_pattern_for", None) != len(self.tools):
            names = "|".join(sorted(map(re.escape, self.tools), key=len, reverse=True))
            self._pattern = re.compile(rf"<({names})>(.*?)</\1>", re.DOTALL | re.IGNORECASE)
            self._pattern_for = len(self.tools)
        return self._pattern

    async def _run_one(self, tag: str, content: str, quiet: bool = False) -> str:
        """Execute one tool call with approval, a timeout and telemetry, reporting it live to the agent timeline.

        quiet=True (background jobs) keeps it out of the foreground request's timeline.
        """
        import asyncio
        import time
        import uuid
        from api.websockets import ws_manager
        from core.approvals import approvals, detail_for, policy
        from core import verifier
        from core.undo import undo
        from core.security import security_manager
        from core import telemetry

        async def emit(payload: dict) -> None:
            if not quiet:
                await ws_manager.broadcast_typed("agent_step", payload)

        step_id = uuid.uuid4().hex[:8]
        logger.info("executing_tool", tool=tag, content=content[:50])
        reason = policy(tag, content)
        if reason:
            await emit({"id": step_id, "tool": tag, "input": f"Waiting for approval: {reason}", "status": "running"})
            if not await approvals.request(tag, detail_for(tag, content), reason):
                security_manager.log_action(tag, content, status="declined")
                telemetry.record(tag, "declined", 0)
                await emit({"id": step_id, "tool": tag, "status": "error", "output": "Declined by user", "ms": 0})
                return (f"\n\n[System Error: The user declined this action ({reason}). Do not retry it; "
                        "ask what they'd like instead.]")

        started = time.perf_counter()
        await emit({"id": step_id, "tool": tag, "input": content[:160], "status": "running"})
        try:
            security_manager.log_action(tag, content)
            before, seen = await undo.prepare(tag, content), await verifier.before(tag, content)
            try:
                result = await asyncio.wait_for(self.tools[tag](content), timeout=_tool_timeout(tag))
            finally:
                changed = await undo.commit(tag, content, before)
            status, summary = "done", str(result)
            if verifier.looks_failed(summary):
                status = "error"
            else:
                worked, found = await verifier.check(tag, content, seen, changed)
                if worked is False:
                    status, summary = "error", f"{summary} — but checking afterwards: {found}. It did not work."
                elif found:
                    summary += f" (Checked: {found}.)"
            block = f"\n\n[System {'Result' if status == 'done' else 'Error'}: {summary}]"
        except asyncio.TimeoutError:
            status, summary = "error", f"{tag} timed out after {_tool_timeout(tag)} s"
            block = f"\n\n[System Error: {summary}]"
        except Exception as e:
            logger.error("tool_execution_failed", tool=tag, error=str(e))
            status, summary = "error", str(e)
            block = f"\n\n[System Error: {summary}]"
        ms = int((time.perf_counter() - started) * 1000)
        telemetry.record(tag, status, ms)
        await emit({"id": step_id, "tool": tag, "status": status, "output": summary[:240], "ms": ms})
        return block

    async def _handle_ppt(self, data: str) -> str:
        parts = data.split("|")
        action = parts[0].strip().lower()
        
        if action == "generate":
            # Format: generate|topic|slide_count|font_key|layout_key|custom_instructions|design_key
            # Empty / "auto" fields let the art director pick a style that suits the topic.
            topic = parts[1].strip() if len(parts) > 1 else "Technology"
            slide_count = int(parts[2].strip()) if len(parts) > 2 and parts[2].strip().isdigit() else 6
            font_key = parts[3].strip() if len(parts) > 3 and parts[3].strip() else "auto"
            layout_key = parts[4].strip() if len(parts) > 4 and parts[4].strip() else "auto"
            custom_instructions = parts[5].strip() if len(parts) > 5 else ""
            design_key = parts[6].strip() if len(parts) > 6 and parts[6].strip() else "auto"
            from core.ppt_generator import generate_ppt
            return await generate_ppt(topic, slide_count, font_key, layout_key, custom_instructions, design_key)
        elif action == "restyle":
            # Format: restyle|filePath|font_key|layout_key
            file_path = parts[1].strip() if len(parts) > 1 else ""
            font_key = parts[2].strip() if len(parts) > 2 else "segoe-ui"
            layout_key = parts[3].strip() if len(parts) > 3 else "neon-dark"
            from core.ppt_generator import restyle_ppt
            return await restyle_ppt(file_path, font_key, layout_key)
        elif action == "learn":
            from core.trend_learner import learn_latest_trends
            return await learn_latest_trends()
        elif action == "status":
            from core.trend_learner import get_trend_status
            status = await get_trend_status()
            return f"Trend Intelligence Status: {json.dumps(status, default=str)}"
        elif action == "fonts":
            from core.ppt_generator import get_available_fonts
            return json.dumps(get_available_fonts())
        elif action == "layouts":
            from core.ppt_generator import get_available_layouts
            return json.dumps(get_available_layouts())
        elif action == "designs":
            from core.ppt_generator import get_available_designs
            return json.dumps(get_available_designs())
        else:
            from core.ppt_generator import generate_ppt
            return await generate_ppt(data)

    async def _handle_analyst(self, data: str) -> str:
        from core.data_analyst import handle_analyst_command
        return await handle_analyst_command(data)

    async def _handle_review(self, data: str) -> str:
        from core.code_reviewer import handle_review_command
        return await handle_review_command(data)

    async def _handle_dash(self, data: str) -> str:
        from core.dashboard_generator import handle_dash_command
        return await handle_dash_command(data)

    async def _handle_debate(self, data: str) -> str:
        from core.debate_arena import handle_debate_command
        return await handle_debate_command(data)

    async def _handle_meeting(self, data: str) -> str:
        from core.meeting_transcript import handle_meeting_command
        return await handle_meeting_command(data)

    async def _handle_workflow(self, data: str) -> str:
        from core.workflow_builder import handle_workflow_command
        return await handle_workflow_command(data)

    async def _handle_knowledge(self, data: str) -> str:
        from core.knowledge_graph import handle_knowledge_command
        return await handle_knowledge_command(data)

    async def _handle_imagen(self, data: str) -> str:
        from core.image_generator import handle_imagen_command
        return await handle_imagen_command(data)

    async def _handle_newsletter(self, data: str) -> str:
        from core.newsletter_composer import handle_newsletter_command
        return await handle_newsletter_command(data)

    async def _handle_predict(self, data: str) -> str:
        from core.trend_predictor import handle_predict_command
        return await handle_predict_command(data)

    async def _handle_weather_lab(self, data: str) -> str:
        from core.weather_station import handle_weather_lab
        return await handle_weather_lab(data)

    async def _handle_stocks(self, data: str) -> str:
        from core.stock_ticker import handle_stocks
        return await handle_stocks(data)

    async def _handle_particles(self, data: str) -> str:
        from core.particle_lab import handle_particles
        return await handle_particles(data)

    async def _handle_agent_forge(self, data: str) -> str:
        from core.agent_framework import handle_agent_forge
        return await handle_agent_forge(data)

    async def _handle_trends(self, data: str) -> str:
        parts = data.split("|", 1)
        action = parts[0].strip().lower()
        
        if action in ["crawl", "learn", "update", "scan"]:
            from core.trend_learner import learn_latest_trends
            return await learn_latest_trends()
        elif action in ["status", "check"]:
            from core.trend_learner import get_trend_status
            status = await get_trend_status()
            return f"Trend Intelligence Status: {json.dumps(status, default=str)}"
        elif action in ["styles", "rules"]:
            from core.trend_learner import get_current_styles
            styles = await get_current_styles()
            return f"Current Design Rules: {json.dumps(styles, default=str)}"
        else:
            # Default to running a full crawl
            from core.trend_learner import learn_latest_trends
            return await learn_latest_trends()

    async def _handle_ppt_merge(self, data: str) -> str:
        parts = data.split("|")
        if len(parts) != 2:
            return "Usage error: <PPT_MERGE>path1|path2</PPT_MERGE>"
        path1, path2 = parts[0].strip(), parts[1].strip()
        from core.ppt_merger import analyze_and_merge_ppts
        out = await analyze_and_merge_ppts(path1, path2)
        if out:
            return f"Successfully merged presentations into: {out}"
        else:
            return "Failed to merge presentations. Ensure both files exist and PowerPoint is available."

    async def _handle_ide(self, data: str) -> str:
        parts = data.split("|", 2)
        action = parts[0].strip().lower() if parts else "status"
        from core.antigravity_ide import antigravity_ide
        if action == "exec":
            cmd = parts[1].strip() if len(parts) > 1 else "dir"
            cwd = parts[2].strip() if len(parts) > 2 else ""
            res = await antigravity_ide.execute_terminal(cmd, cwd)
            return json.dumps(res, default=str)
        elif action == "list":
            path_str = parts[1].strip() if len(parts) > 1 else ""
            res = await antigravity_ide.list_directory(path_str)
            return json.dumps(res, default=str)
        elif action == "read":
            path_str = parts[1].strip() if len(parts) > 1 else ""
            res = await antigravity_ide.read_file(path_str)
            return json.dumps({k: v for k, v in res.items() if k != "content"} | {"snippet": str(res.get("content", ""))[:500]}, default=str)
        elif action == "ai":
            sub_act = parts[1].strip() if len(parts) > 1 else "refactor"
            code_txt = parts[2].strip() if len(parts) > 2 else ""
            res = await antigravity_ide.ai_code_action(sub_act, code_txt, "typescript")
            return res.get("result", "No result")
        else:
            return f"Antigravity IDE Ready. Workspace: {antigravity_ide.workspace}"

    async def _handle_readscreen(self, data: str) -> str:
        from core.screen_reader import screen_reader
        res = await screen_reader.read_screen_content()
        return json.dumps(res, default=str)

    async def _handle_logmeal(self, data: str) -> str:
        from core.nutrition_tracker import nutrition_tracker
        res = nutrition_tracker.log_meal(data.strip())
        return json.dumps(res, default=str)

    async def _handle_getdiary(self, data: str) -> str:
        from core.diary_summarizer import diary_summarizer
        entries = diary_summarizer.get_entries()
        return json.dumps(entries, default=str)

    async def _handle_redact(self, data: str) -> str:
        from core.pii_redactor import pii_redactor
        return pii_redactor.redact(data)

    async def _handle_mcp(self, data: str) -> str:
        from core.mcp_runner import mcp_runner, format_result
        parts = [p.strip() for p in data.split("|")]
        action = parts[0].lower()
        if action == "list":
            return json.dumps(mcp_runner.list_servers(), default=str)
        if action == "tools":
            return mcp_runner.prompt_block().strip() or "No MCP servers are running."
        if action == "register" and len(parts) >= 3:
            return json.dumps(mcp_runner.register_server(parts[1], "|".join(parts[2:])))
        if action == "remove" and len(parts) >= 2:
            return await mcp_runner.remove_server(parts[1])
        if action == "call":
            parts = parts[1:]
        # call|server|tool|json  (the 'call|' prefix is optional for older prompts)
        if len(parts) < 2:
            return "Usage: <MCP>call|server|tool|{json args}</MCP>, <MCP>tools</MCP>, <MCP>list</MCP>"
        s_name, t_name = parts[0], parts[1]
        raw_args = "|".join(parts[2:]) or "{}"
        try:
            args = json.loads(raw_args)
        except ValueError:
            return f"The arguments for {s_name}|{t_name} must be valid JSON."
        return format_result(await mcp_runner.call_tool(s_name, t_name, args))

    async def _handle_location(self, data: str) -> str:
        from core.geo_location import geo_location
        return json.dumps(geo_location.get_location(), default=str)

    async def _handle_dictation_history(self, data: str) -> str:
        from core.dictation_history import dictation_history
        return json.dumps(dictation_history.get_history(), default=str)


# Singleton
tool_registry = ToolRegistry()
