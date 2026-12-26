"""Background jobs — long tasks that keep running while you carry on talking.

  "research the best budget laptops in the background and tell me when you're done"
  <JOB>start|Research the best budget laptops of 2026 and save a comparison to Desktop\\laptops.md</JOB>
  <JOB>list</JOB>   <JOB>cancel|id</JOB>

Each job is its own agent loop (up to MAX_STEPS tool rounds), independent of the conversation: a new
message doesn't cancel it. Risky steps still stop for approval. When it finishes, the result is posted to
the chat, raised as a desktop notification and announced if Astryx isn't mid-conversation.
"""

from __future__ import annotations

import asyncio
import re
import time
import uuid
from datetime import datetime

import structlog

logger = structlog.get_logger(__name__)

MAX_STEPS = 10
MAX_PARALLEL = 3

JOB_STYLE = (
    "\n\nBACKGROUND JOB MODE — you are working alone on a task the user handed off; they are not watching. "
    "Work through it step by step with tools until it is truly done (search, read sources, write files, verify). "
    "Do not ask the user questions; make sensible assumptions and note them. When finished, reply with a "
    "concise report: what you did, the key findings, and where any output was saved. No tool tags in the report."
)


class Jobs:
    def __init__(self) -> None:
        self.jobs: dict[str, dict] = {}
        self._tasks: dict[str, asyncio.Task] = {}

    def listing(self) -> list[dict]:
        return sorted(self.jobs.values(), key=lambda j: j["started"], reverse=True)[:20]

    async def _broadcast(self) -> None:
        from api.websockets import ws_manager
        await ws_manager.broadcast_typed("jobs_data", {"jobs": self.listing()})

    def start(self, task: str) -> str:
        running = sum(1 for j in self.jobs.values() if j["status"] == "running")
        if running >= MAX_PARALLEL:
            return f"{running} background jobs are already running; wait for one to finish or cancel one."
        jid = uuid.uuid4().hex[:6]
        self.jobs[jid] = {"id": jid, "title": task[:90], "task": task, "status": "running", "step": 0,
                          "started": time.time(), "finished": None, "result": ""}
        self._tasks[jid] = asyncio.create_task(self._run(jid))
        asyncio.create_task(self._broadcast())
        return f"Started background job {jid}: “{task[:90]}”. I'll let you know when it's done."

    def cancel(self, jid: str) -> str:
        task = self._tasks.get(jid.strip())
        if not task or task.done():
            return f"No running job with id {jid}."
        task.cancel()
        return f"Cancelling job {jid}."

    async def _run(self, jid: str) -> None:
        from config import settings
        from core.local_llm_client import lm_client
        from core.orchestrator import BASE_PROMPT, CODE_AND_AGENT_STYLE
        from core.tool_catalog import tools_block
        from core.tool_registry import tool_registry
        from core.web_intel import search, format_hits
        job = self.jobs[jid]
        # Start from live sources so the report is researched, not recalled (in testing a job answered from
        # memory and got the facts wrong)
        try:
            seed = format_hits(await search(job["task"], n=8))
        except Exception:
            seed = "No search results."
        messages = [
            {"role": "system", "content": BASE_PROMPT + tools_block(job["task"]) + CODE_AND_AGENT_STYLE + JOB_STYLE
             + "\n\nBase every fact on sources (these search results, or pages you read with <BROWSE>read|url</BROWSE>), "
               "cite them, and say plainly what you couldn't verify."
             + f"\n\nCurrent local date and time: {datetime.now():%A, %d %B %Y, %I:%M %p}."},
            {"role": "user", "content": f"{job['task']}\n\nInitial web search results:\n{seed}"},
        ]
        report = ""
        try:
            for step in range(1, MAX_STEPS + 1):
                job["step"] = step
                await self._broadcast()
                reply = await lm_client.chat(messages, model=settings.GROQ_MODEL_CODING, temperature=0.4,
                                             max_tokens=2500, reasoning_effort="medium")
                messages.append({"role": "assistant", "content": reply})
                result_text, ran = await tool_registry.process_response(reply, quiet=True)
                if not ran:
                    report = reply
                    break
                observation = result_text.replace(reply, "").strip()[:6000]
                last = step == MAX_STEPS - 1
                messages.append({"role": "system", "content": f"Observation (step {step}): {observation}\n\n"
                                 + ("Final step: write the report now, no more tools." if last else
                                    "Continue with the next step, or write the report if the task is complete.")})
            else:
                report = "I hit the step limit before finishing. Partial progress:\n" + reply
            job["status"] = "done"
        except asyncio.CancelledError:
            job["status"], report = "cancelled", "Cancelled."
        except Exception as e:
            logger.error("job_failed", id=jid, error=str(e))
            job["status"], report = "failed", f"The job failed: {e}"
        report = re.sub(r"<think>.*?</think>|<([A-Z_]+)>.*?</\1>", "", report, flags=re.DOTALL).strip()
        report = re.sub(r"^\[\w+\]\s*", "", report)   # emotion tags are for live speech only
        job["result"], job["finished"] = report, time.time()
        await self._broadcast()
        if job["status"] != "cancelled":
            await self._announce(job)

    async def _announce(self, job: dict) -> None:
        from api.websockets import ws_manager
        from core.routines import Routines
        from core.voice_engine import voice_engine
        ok = job["status"] == "done"
        head = f"**Background job {'finished' if ok else 'failed'} — {job['title']}**"
        await ws_manager.broadcast_typed("chat_response", {
            "id": f"job-{job['id']}", "content": f"{head}\n\n{job['result']}", "model": "background-job", "done": True})
        await ws_manager.broadcast_typed("routine_fired", {
            "title": f"Astryx · job {'done' if ok else 'failed'}", "body": job["title"]})
        if not Routines._busy():
            await voice_engine.speak(f"Your background job is {'done' if ok else 'stuck'}: {job['title'][:80]}."
                                     f"{' The report is in the chat.' if ok else ''}")

    async def handle_command(self, data: str) -> str:
        parts = [p.strip() for p in (data or "list").split("|", 1)]
        action = parts[0].lower()
        if action in ("start", "run", "new") and len(parts) > 1:
            return self.start(parts[1])
        if action in ("cancel", "stop") and len(parts) > 1:
            return self.cancel(parts[1])
        if action == "list" or not data:
            if not self.jobs:
                return "No background jobs."
            return "Background jobs:\n" + "\n".join(
                f"- {j['id']} [{j['status']}, step {j['step']}] {j['title']}" for j in self.listing())
        return self.start(data.strip())   # <JOB>task description</JOB>


jobs = Jobs()


# "…in the background and tell me when you're done" — start the job directly rather than hoping the model
# picks the tool (in testing it answered inline and claimed the background task was finished)
_BG_RE = re.compile(r"\b(in the background|as a background (?:task|job)|background (?:task|job)[: ]|"
                    r"(?:let|tell|ping|notify) me(?: know)? when (?:you(?:'re| are)|it(?:'s| is)) (?:done|finished|ready)|"
                    r"while I (?:work|do something else|keep working))\b", re.IGNORECASE)


def try_fast_job(message: str) -> str | None:
    if not _BG_RE.search(message) or re.search(r"\b(list|cancel|stop|status of)\b.*\bjobs?\b", message, re.IGNORECASE):
        return None
    task = _BG_RE.sub("", message)
    task = re.sub(r"^\s*(?:hey\s+)?(?:astryx[,\s]+)?(?:please\s+|can you\s+|could you\s+)?", "", task, flags=re.IGNORECASE)
    task = re.sub(r"\s*(?:,|\band\b)\s*(?=[.!?]?\s*$)", "", task).strip(" ,.!?")
    return jobs.start(task) if len(task) > 8 else None
