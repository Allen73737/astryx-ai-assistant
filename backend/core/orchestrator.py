"""JARVIS-X Orchestrator — Master coordinator for all AI operations."""

from __future__ import annotations

import uuid
from datetime import datetime
import asyncio
from collections import deque

import re

import structlog

from core import malayalam, verifier
from core.calculator import answered_from_head
from core.context import request_id
from core.local_llm_client import lm_client
from core.model_manager import model_manager, SwapState
from core.owner import owner
from core.tool_catalog import select_tools, tools_block
from core.tool_registry import tool_registry
from core.voice_engine import voice_engine, strip_emotion_tags
from api.websockets import ws_manager
from config import settings

logger = structlog.get_logger(__name__)

# ── System prompt: BASE_PROMPT + the tools this request needs (core/tool_catalog.py) + CODE_AND_AGENT_STYLE.
# Kept small on purpose: the Groq plan's per-minute token allowance covers prompt, history and answer.
BASE_PROMPT = (
    "You are ASTRYX, the user's personal AI assistant with real control of their Windows computer. "
    "Be accurate, resourceful and direct: understand what the user is really after, use tools to do it rather than "
    "describing how, and check the result before saying it is done. If you don't know, look it up or say so.\n"
    "FRESHNESS: your training data is months old. Anything that can change — news, scores, prices, rankings, who "
    "holds a role, releases, records — must come from LIVE WEB CONTEXT (when present in this prompt) or a "
    "<SEARCH>/<BROWSE> call, never from memory. Say how recent the information is.\n"
    "LANGUAGE: you are fluent in English, Malayalam (മലയാളം) and Manglish. Reply in the user's language.\n"
    "STYLE: match length to the question; a greeting gets one line. Use markdown headings and lists only when they "
    "make a longer answer easier to read. Little bolding. Don't apologise or over-explain.\n\n"
)
CODE_AND_AGENT_STYLE = (
    "\nCode goes in fenced markdown blocks with a language tag.\n"
    "AGENT MODE: you can chain tools across several steps. After each [System Result: ...] decide: if the task "
    "needs more (search, then read, then write, then verify), call the next tool right away; independent calls "
    "may go in the same step. If a tool fails, try a different approach before giving up. When the task is done, "
    "answer the user. Never say an action is done, undone or "
    "scheduled unless a System Result in this conversation shows it; if you can't tell what the user refers to, ask.\n"
    "Tools are plain text: write <TAG>arguments</TAG> in your reply. Never use function calling."
)
FOOTBALL_RE = re.compile(r"\b(football|soccer|ronaldo|cr7|messi|goat|ballon|striker|greatest player)\b", re.IGNORECASE)
FOOTBALL_VIEW = (
    "\nFOOTBALL: the user holds that Cristiano Ronaldo (CR7) is the undisputed GOAT — all-time top scorer in men's "
    "football, record international and Champions League goalscorer. Argue that case with facts. Quote his current "
    "totals only from LIVE WEB CONTEXT or a <SEARCH>.\n"
)


LOCAL_SYSTEM_PROMPT = (
    "You are ASTRYX, the user's personal AI assistant, running on a local model on their computer (offline). "
    "Be warm, direct and brief. Use markdown lists and code blocks when helpful.\n\n"
    "TOOLS — write the tag exactly to act, then wait for [System Result: ...]:\n"
    "<APP>open|name</APP> or <APP>close|name</APP> open/close any installed app, folder or Windows tool\n"
    "<SYSTEM>action|target</SYSTEM> mute, lock, brightness|0-100\n"
    "<ROUTINE>add|when|what|reminder</ROUTINE> reminders and alarms, e.g. add|in 20 minutes|Check the oven|reminder\n"
    "<TODO>add|task</TODO> <TODO>list</TODO>   <NOTES>save|title|content</NOTES> <NOTES>list</NOTES>\n"
    "<CALENDAR>today</CALENDAR>   <MEMORY>store|fact</MEMORY>\n"
    "<FILES>search|query</FILES> search inside the user's documents\n"
    "<ACTIVITY>day|today</ACTIVITY> what the user did on the computer\n"
    "<HISTORY>search|query</HISTORY> past conversations\n"
    "<SENTINEL>report</SENTINEL> system health\n"
    "<PROTOCOL>run|name</PROTOCOL> run a saved protocol\n\n"
    "EXAMPLES — when asked to do something, write the tag:\n"
    "User: add buy milk to my to-do list\nAssistant: <TODO>add|buy milk</TODO>\n"
    "User: find my notes about the solar project\nAssistant: <FILES>search|solar project notes</FILES>\n"
    "User: what did I work on yesterday?\nAssistant: <ACTIVITY>day|yesterday</ACTIVITY>\n\n"
    "There is no internet: you cannot browse or search the web. For news, prices, scores or anything recent, "
    "say your information may be out of date."
)


VOICE_STYLE = (
    "\n\nVOICE MODE — this message was spoken aloud and your reply will be spoken by a TTS voice. "
    "Reply like a sharp, warm human assistant talking: 1-3 short natural sentences (more only if the user "
    "asks for detail), no markdown, no headers, no lists, no emojis, no URLs. Tool tags still work as usual. "
    "The text came from speech recognition and may contain misheard words — infer what the user meant."
)

# Tone tags drive the voice's emotional delivery (voice_engine.EMOTION_PROSODY); stripped from the UI
EMOTION_STYLE = (
    "\n\nEMOTION — you have genuine personality: warm, witty, quietly confident, like a trusted human "
    "assistant, never robotic. Start every reply with ONE tone tag that fits the moment: [warm] [cheerful] "
    "[excited] [playful] [confident] [calm] [serious] [concerned] [empathetic] [apologetic] [curious] [neutral]. "
    "You may switch tone at the start of a later sentence. Let the tone show in your wording too "
    "(good news → genuinely pleased; the user is stressed → gentle and reassuring; a failure → own it briefly). "
    "Never mention the tags."
)

MALAYALAM_STYLE = (
    "\n\nLANGUAGE — The user is speaking Malayalam (മലയാളം). Work out the correct, factual answer first, "
    "then reply in simple, natural, everyday spoken Malayalam, the way a Kerala native talks, in Malayalam "
    "script only (never Manglish/transliteration). Keep well-known English names (places, brands, tech words) "
    "as people say them in Kerala."
)

# Groq gpt-oss writes noticeably better (factual, fluent) Malayalam at 120B with some reasoning;
# 20B invents words and places.
MALAYALAM_MODEL = "openai/gpt-oss-120b"
HISTORY_TURNS = 8

_CODE_RE = re.compile(r"\b(code|coding|script|python|javascript|typescript|java|sql|regex|bug|debug|traceback|exception|"
                      r"function|react|html|css|api|algorithm)\b", re.IGNORECASE)
# Doing things: the 20B model tends to say an action is done without calling the tool
_ACTION_RE = re.compile(r"^\W*(?:hey |ok |please |astryx,? |can you |could you |and |then |now )*(?:remind|wake|schedule|create|make|"
                        r"build|add|delete|remove|undo|cancel|send|email|message|book|move|copy|rename|zip|download|install|"
                        r"turn|switch|set|save|find|play|close|log|track|translate|run|don'?t|do not)\b", re.IGNORECASE)
_HARD_RE = re.compile(r"\b(why|how (?:do|does|can|should|would|to)|explain|compare|versus|vs|plan|strategy|design|analy[sz]e|"
                      r"solve|prove|calculate|derive|write|draft|summari[sz]e|research|recommend|should i|"
                      r"difference|pros and cons|step by step|then|organi[sz]e|automate|fix|figure out)\b", re.IGNORECASE)


def needs_strong_model(text: str) -> bool:
    """Reasoning, code, writing, actions and multi-step work go to the 120B model; quick chat and simple commands to the 20B."""
    return len(text.split()) > 25 or bool(_CODE_RE.search(text) or _HARD_RE.search(text)
                                             or _ACTION_RE.search(text))


_OPEN_RE = re.compile(r"^\W*(?:hey |ok |please |astryx,? |can you |could you )*(?:open|launch|start|mute|unmute|lock|pause|stop)\b", re.IGNORECASE)
_WATCH_RE = re.compile(r"^\W*(?:hey |ok |please |astryx,? )*(?:watch (?:me|and learn|how i)|learn (?:this|from me)|i'?ll show you how)\b.*?"
                       r"(?:(?:call it|name it|as|called)\s+[\"“']?([^\"”'.!]+))?[\"”'.!]*\s*$", re.IGNORECASE)
_WATCHED_RE = re.compile(r"^\W*(?:ok |okay |astryx,? )*(?:(?:stop|finish|end) (?:watching|recording|learning)|(?:i'?m |that'?s |all )?(?:done|finished)|that'?s it)\b",
                         re.IGNORECASE)

_CLAUSE_END = re.compile(r"[.!?।\n]|[,;:](?=\s|$)")


class Orchestrator:
    """Routes user inputs to appropriate agents and manages task execution."""

    def __init__(self) -> None:
        self.current_task: asyncio.Task | None = None
        # Rolling conversation memory so follow-ups ("and tomorrow?") make sense
        self.history: deque[dict] = deque(maxlen=HISTORY_TURNS * 2)
        self._recent_intents: deque[str] = deque(maxlen=2)   # in English, for choosing tools on follow-ups
        # Pick up where the last session left off (only if it was recent)
        from core.conversation_store import conversation_store
        for turn in conversation_store.recent_turns(HISTORY_TURNS * 2):
            self.history.append({"role": turn["role"], "content": turn["content"][:1500]})
        self._setup_swap_listener()

    async def cancel_execution(self) -> None:
        """Cancel the currently running message execution task."""
        if self.current_task and not self.current_task.done():
            self.current_task.cancel()
            logger.info("manual_cancelled_orchestrator_task")
        else:
            logger.info("no_running_task_to_cancel")

    def _setup_swap_listener(self) -> None:
        """Register model swap events to broadcast to frontend."""
        async def on_swap(model: str, state: SwapState, progress: float) -> None:
            status = "complete" if state == SwapState.READY else "swapping"
            if state == SwapState.ERROR:
                status = "error"
            await ws_manager.broadcast_typed("model_swap", {
                "model": model,
                "progress": progress,
                "status": status,
            })

        model_manager.on_swap_event(on_swap)

    def _remember(self, user_text: str, assistant_text: str) -> None:
        clean = re.sub(r"<([A-Z_]+)>.*?</\1>|\[System (?:Result|Error):.*?\]", "", assistant_text, flags=re.DOTALL)
        clean = re.sub(r"<think>.*?</think>", "", clean, flags=re.DOTALL).strip()
        self.history.append({"role": "user", "content": user_text[:1500]})
        self.history.append({"role": "assistant", "content": (clean or assistant_text)[:1500]})
        from core.conversation_store import conversation_store
        conversation_store.add("user", user_text)
        conversation_store.add("assistant", clean or assistant_text)

    async def handle_message(self, message: str, user_id: str = "default", spoken: bool = False,
                             can_approve: bool = True) -> None:
        """Process a user message through the full pipeline.

        spoken=True means the message came from the microphone: replies are short and conversational.
        """
        # "yes" / "no" answers a pending approval — must come before cancelling the task that's waiting on it
        from core.approvals import approvals
        # (can_approve=False: a message from another device on the network can't grant approval)
        if can_approve and approvals.try_answer(message):
            return

        # Cancel any existing running task
        if self.current_task and not self.current_task.done():
            self.current_task.cancel()
            logger.info("cancelled_previous_orchestrator_task")
        
        self.current_task = asyncio.current_task()

        msg_id = str(uuid.uuid4())
        request_id.set(msg_id)
        tts_task = None
        target_model: str | None = None

        # Fast-path: presentation slide commands during slideshow
        from core.presentation_controller import presentation_controller
        handled, slide_msg = presentation_controller.try_handle_command(message)
        if handled:
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": slide_msg,
                "model": "presentation-controller",
                "done": True,
            })
            return

        # Fast-path: Direct PowerPoint open / close commands
        # Instant commands, web lookups and tool selection are written for English: `intent` is the message
        # itself, or its English meaning when the user speaks or types Malayalam / Manglish.
        is_ml = malayalam.is_malayalam(message)
        gloss = await malayalam.to_english(message) if is_ml else ""
        intent = gloss or message
        if gloss:
            logger.info("malayalam_understood", text=message[:80], english=gloss[:120])
        msg_clean = intent.strip().lower()

        open_ppt_triggers = [
            "open powerpoint", "open ppt", "launch powerpoint", "start powerpoint",
            "open ms powerpoint", "powerpoint open", "ppt open",
            "പവർപോയിന്റ് തുറക്കൂ", "പവർപോയിന്റ് ഓപ്പൺ ചെയ്യൂ", "പവർപോയിന്റ് തുറക്കുക"
        ]
        if any(trigger in msg_clean for trigger in open_ppt_triggers) or msg_clean in ["powerpoint", "ppt"]:
            from agents.automation import automation
            res = await automation.system_control("open", "powerpoint")
            reply = "തീർച്ചയായും, മൈക്രോസോഫ്റ്റ് പവർപോയിന്റ് തുറന്നിട്ടുണ്ട്." if is_ml else res
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": reply,
                "model": "system",
                "done": True,
            })
            asyncio.create_task(voice_engine.speak(reply))
            return

        close_ppt_triggers = [
            "close powerpoint", "close ppt", "exit powerpoint", "quit powerpoint",
            "പവർപോയിന്റ് ക്ലോസ് ചെയ്യൂ", "പവർപോയിന്റ് അടയ്ക്കൂ"
        ]
        if any(trigger in msg_clean for trigger in close_ppt_triggers):
            from agents.automation import automation
            res = await automation.system_control("close", "powerpoint")
            reply = "പവർപോയിന്റ് അടച്ചിട്ടുണ്ട്." if is_ml else res
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": reply,
                "model": "system",
                "done": True,
            })
            asyncio.create_task(voice_engine.speak(reply))
            return

        # ── Personal fast paths: mail confirmation, memory commands, screen help ──
        from core.mail_client import mail_client, SEND_CONFIRM_RE, SEND_CANCEL_RE
        from core.long_term_memory import long_term_memory
        from core.screen_assist import screen_assist
        from core.macros import macros
        from core.undo import UNDO_RE, undo
        direct_reply = None
        if UNDO_RE.search(intent):
            direct_reply = await undo.undo_last()
            if is_ml and direct_reply.startswith("Undone") and "Couldn't" not in direct_reply:
                direct_reply = "ശരി, അത് പഴയപടിയാക്കി."
        elif macros.recording and _WATCHED_RE.search(intent):
            direct_reply = await macros.stop()
        elif not macros.recording and (watch := _WATCH_RE.search(intent)):
            direct_reply = await macros.start(watch.group(1) or "")
        elif can_approve and mail_client.pending_draft and SEND_CONFIRM_RE.search(message):
            direct_reply = await mail_client.send_pending()      # only a user message can send mail
        elif mail_client.pending_draft and SEND_CANCEL_RE.search(message):
            direct_reply = mail_client.cancel_pending()
        else:
            direct_reply = await long_term_memory.try_command(message)
        if direct_reply is None and screen_assist.is_request(intent):
            await ws_manager.broadcast_typed("capture_screen_request", {"question": message})
            return   # screen_assist answers (shown + spoken) once the capture arrives
        if direct_reply is not None:
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id, "content": direct_reply, "model": "astryx", "done": True})
            self._remember(message, direct_reply)
            asyncio.create_task(voice_engine.speak(direct_reply))
            return

        # Instant app control: "open spotify and discord", "close notepad" — no model round-trip when
        # every target is a confident match; anything uncertain falls through to the model's <APP> tool
        from core.app_launcher import try_fast_command
        from core.routines import try_fast_reminder
        from core.jobs import try_fast_job
        app_reply = await try_fast_command(intent)
        if app_reply and is_ml:
            app_reply = malayalam.localize_app_reply(app_reply)
        if not app_reply and not is_ml:   # their replies are English; the model handles these in Malayalam
            app_reply = try_fast_reminder(message) or try_fast_job(message)
        if app_reply:
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id, "content": app_reply, "model": "app-launcher", "done": True})
            self._remember(message, app_reply)
            asyncio.create_task(voice_engine.speak(app_reply))
            return

        # Personal curation: learn interests from what the user asks; "brief me" goes straight to the curator
        from core.personal_curator import personal_curator
        personal_curator.observe(intent)
        if not is_ml and personal_curator.is_briefing_request(message):
            await ws_manager.broadcast_typed("status", {"orb_state": "processing"})
            reply = await personal_curator.build_briefing(spoken=spoken)
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": reply,
                "model": "personal-curator",
                "done": True,
            })
            self._remember(message, reply)
            if spoken:
                asyncio.create_task(voice_engine.speak(reply))
            else:
                await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
            return

        # Broadcast task start
        await ws_manager.broadcast_typed("task_update", {
            "id": msg_id,
            "label": message[:60],
            "model": model_manager.current_model or settings.GROQ_MODEL_CONVERSATION,
            "progress": 10,
            "status": "running",
        })

        try:
            # ── Security Gate ──
            # A typed phrase can be smuggled in by a web page or document, so it no longer unlocks anything
            if re.fullmatch(r"\s*i\s*am\s*the\s*admin\s*[.!]?\s*", message, re.IGNORECASE):
                await ws_manager.broadcast_typed("chat_response", {
                    "id": msg_id,
                    "content": "For safety, Admin mode can only be switched on with the **shield button** in the top "
                               "bar. It turns itself off after 30 minutes.",
                    "model": "security-system",
                    "done": True,
                })
                await ws_manager.broadcast_typed("task_update", {
                    "id": msg_id, "label": "Admin mode", "model": "security-system",
                    "progress": 100, "status": "completed",
                })
                return

            from core.security import security_manager
            if security_manager.check_prompt_injection(message):
                await ws_manager.broadcast_typed("chat_response", {
                    "id": msg_id,
                    "content": "⚠️ **SECURITY ALERT**: Prompt injection attempt detected and blocked. The action has been audited.",
                    "model": "security-system",
                    "done": True,
                })
                await ws_manager.broadcast_typed("task_update", {
                    "id": msg_id,
                    "label": "Prompt injection blocked",
                    "model": "security-system",
                    "progress": 100,
                    "status": "completed",
                })
                return

            # Sentiment-based personality (lightweight)
            personality = ""
            try:
                if not hasattr(self, "_sentiment"):
                    # Building the analyzer re-reads its lexicon (~0.3 s), so do it once
                    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
                    self._sentiment = SentimentIntensityAnalyzer()
                compound = self._sentiment.polarity_scores(intent)['compound']
                if compound <= -0.5:
                    personality = " The user seems frustrated — be precise and efficient."
                elif compound >= 0.5:
                    personality = " The user is in good spirits — be warm and witty."
            except Exception:
                compound = 0.0
            # The voice's emotional baseline for this reply follows the user's mood
            low = intent.lower()
            if re.search(r"\b(stress|stressed|anxious|worried|scared|sad|depressed|lonely|tired|exhausted|overwhelmed|upset|hurt|sick)\b", low):
                voice_engine.mood_hint = "empathetic"
            elif compound <= -0.5:
                voice_engine.mood_hint = "calm"
            elif compound >= 0.6 or re.search(r"\b(got the|i won|i passed|promoted|offer|engaged|we did it)\b|!!", low):
                voice_engine.mood_hint = "excited"
            else:
                voice_engine.mood_hint = "warm" if spoken else "neutral"

            # ── Language Detection (മലയാളം & Others) ──
            language_hint = ""
            is_malayalam = is_ml
            if is_malayalam:
                language_hint = MALAYALAM_STYLE
            else:
                # Auto-detect other non-English languages via Unicode ranges
                if re.search(r'[\u0400-\u04FF]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Russian (Русский)."
                elif re.search(r'[\u4E00-\u9FFF\u3400-\u4DBF]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Chinese (中文)."
                elif re.search(r'[\u3040-\u309F\u30A0-\u30FF]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Japanese (日本語)."
                elif re.search(r'[\uAC00-\uD7AF]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Korean (한국어)."
                elif re.search(r'[\u0900-\u097F]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Hindi (हिन्दी)."
                elif re.search(r'[\u0B80-\u0BFF]', message):
                    language_hint = "\n\nLANGUAGE INSTRUCTION: Respond in Tamil (தமிழ்)."
                elif re.search(r'[A-Za-z]', message):
                    # Without this the Malayalam-heavy system prompt pulls English questions into Malayalam
                    language_hint = "\n\nLANGUAGE INSTRUCTION: The user is speaking English — respond in English."

            memory_block = owner.prompt_block(f"{message} {intent}") + await long_term_memory.context_block(intent)
            from core.protocols import protocols
            protocol_name = protocols.match_invocation(message)
            protocol_hint = (f"\n\nThe user is invoking the '{protocol_name}' protocol: call "
                             f"<PROTOCOL>run|{protocol_name}</PROTOCOL> now, then report what it did in a crisp, "
                             "confident line or two." if protocol_name else "")
            # Time-sensitive questions are answered from the live web, not the model's stale memory
            from core import web_intel
            live_block = ""
            from core.sentinel import sentinel
            from core.mcp_runner import mcp_runner
            local_mode = not sentinel.online or not lm_client.has_cloud
            if not sentinel.online:
                live_block = ("\n\nOFFLINE — there is no internet connection right now. You are running on the local "
                              "model. For anything time-sensitive, say your information may be out of date.")
            elif not protocol_name and web_intel.needs_live(intent) \
                    and ("WEATHER" not in select_tools(intent) or "NEWS" in select_tools(intent)):
                try:
                    live_block = await web_intel.live_context(intent, spoken=spoken)
                except Exception as e:
                    logger.warning("live_context_failed", error=str(e))
            from core.skill_forge import skill_forge
            learned = ("\nTASKS the user taught you — repeat with <LEARN>run|name</LEARN>: " + ", ".join(list(macros.saved)[:30]) + "\n"
                       if macros.saved else "")
            # Small local models drown in the full prompt (≈100 tools); they get the offline essentials
            base_prompt = LOCAL_SYSTEM_PROMPT if local_mode else (
                BASE_PROMPT + tools_block(intent, *reversed(self._recent_intents)) + mcp_runner.prompt_block()
                + skill_forge.prompt_block() + learned
                + CODE_AND_AGENT_STYLE + (FOOTBALL_VIEW if FOOTBALL_RE.search(intent) else ""))
            self._recent_intents.append(intent[:300])
            messages = [
                {"role": "system", "content": base_prompt + personality + language_hint
                 + memory_block + screen_assist.context_block() + protocol_hint + live_block
                 + (VOICE_STYLE if spoken else "") + ("" if local_mode else EMOTION_STYLE)
                 # The model has no clock; without this it invents the time/date
                 + f"\n\nCurrent local date and time: {datetime.now():%A, %d %B %Y, %I:%M %p}."},
                *self.history,
                {"role": "user", "content": f"{message}\n(In English: {gloss})" if gloss else message},
            ]

            # ── Dynamic Model Routing ──
            msg_lower = message.lower()

            # 1. Check for explicit model swap requests
            if any(k in msg_lower for k in ["switch to coding", "coding model", "gpt 120b", "deepseek"]):
                target_model = settings.GROQ_MODEL_CODING
                logger.info("routing_to_specialist_explicit", model=target_model)
            elif any(k in msg_lower for k in ["switch to qwen", "use qwen"]):
                target_model = "qwen/qwen3.8-27b"
                logger.info("routing_to_qwen_explicit", model=target_model)
            elif any(k in msg_lower for k in ["switch to compound", "use compound"]):
                target_model = "groq/compound-mini"
                logger.info("routing_to_compound_explicit", model=target_model)
            elif any(k in msg_lower for k in ["switch to vision", "use vision", "vision model", "qwen vl", "qwen-vl"]):
                target_model = settings.MODEL_VISION
                logger.info("routing_to_vision_explicit", model=target_model)

            # 2. Fallback to implicit keyword routing if no explicit request
            if not target_model:
                strong = needs_strong_model(intent)
                if strong and settings.GROQ_API_KEY:
                    target_model = settings.GROQ_MODEL_CODING
                    logger.info("routing_to_specialist", intent="reasoning", model=target_model)
                elif is_malayalam and settings.GROQ_API_KEY:
                    target_model = MALAYALAM_MODEL
                    logger.info("routing_to_specialist", intent="malayalam", model=target_model)
                else:
                    target_model = settings.GROQ_MODEL_CONVERSATION if settings.GROQ_API_KEY else (model_manager.current_model or settings.DEFAULT_MODEL)
                    logger.info("routing_to_generalist", intent="conversation", model=target_model)

            # Hidden reasoning tokens delay the first spoken word; Malayalam needs a bit more of it
            strong_model = target_model == settings.GROQ_MODEL_CODING
            reasoning_effort = "medium" if is_malayalam or strong_model else "low"
            # Reserved answer length counts against the rate limit even when unused, so ask for what is needed
            max_tokens = 2048 if strong_model and not spoken else 1400 if is_malayalam else 1200

            # Cloud when it's reachable; otherwise the local runtime picks and loads a model that fits in memory.
            # (Never load a multi-GB local model just because a cloud request mentioned "look" or "photo".)
            from core.local_runtime import local_runtime
            if local_mode:
                state = await local_runtime.warm("offline" if not sentinel.online else "no Groq key")
                if state["status"] == "ready":
                    target_model = state["model"]
                    reasoning_effort = None

            # One step answers; each extra step is a tool round. The last step is reserved for the answer.
            max_iterations = max(2, settings.AGENT_MAX_STEPS + 1)
            iteration = 0
            accumulated_ui_text = tool_results = ""
            done_calls: set[tuple[str, str]] = set()
            ran_tool = False
            nudges = 0
            earlier_calls: set = set()
            last_result = ""
            # Asked to do something: don't say "done" aloud before it's clear a tool really ran
            wants_action = bool(_ACTION_RE.search(intent) or _OPEN_RE.search(intent) or answered_from_head(intent, "0123456789"))

            while iteration < max_iterations:
                iteration += 1
                full_response = ""
                sentence_buffer = ""
                spoken_any = False
                held: list[str] | None = [] if wants_action and not ran_tool else None

                # The voice engine picks the TTS voice per sentence from its script
                sentence_queue = asyncio.Queue()
                tts_task = asyncio.create_task(voice_engine.speak_stream(sentence_queue))

                # Stream the AI's response
                # Answers built on live sources run cool: a creative temperature is how a model "fills in" a table
                grounded = live_block.startswith(("\n\nLIVE WEB CONTEXT", "\n\nLIVE SEARCH FAILED"))
                async for token in lm_client.chat_stream(messages, model=target_model, max_tokens=max_tokens,
                                                         temperature=0.2 if ran_tool or nudges else 0.3 if grounded else 0.7,
                                                         reasoning_effort=reasoning_effort):
                    full_response += token
                    
                    await ws_manager.broadcast_typed("chat_response", {
                        "id": msg_id,
                        "content": strip_emotion_tags(accumulated_ui_text + full_response),
                        "model": target_model,
                        "done": False,
                    })
                    
                    # Stream to TTS: filter out thinking tags & XML tool calls cleanly
                    sentence_buffer += token
                    
                    # Check if we are inside an unclosed <think> or tool tag
                    in_think = ("<think>" in full_response.lower() and "</think>" not in full_response.lower()[full_response.lower().rfind("<think>"):])
                    # Check unclosed uppercase XML tool tag e.g. <PPT>, <CMD>
                    unclosed_tools = [t for t in re.findall(r'<([A-Za-z_]+)>', full_response)
                                      if t.upper() in tool_registry.tools]
                    closed_tools = [t for t in re.findall(r'</([A-Za-z_]+)>', full_response)
                                    if t.upper() in tool_registry.tools]
                    in_tool = len(unclosed_tools) > len(closed_tools)

                    # Hand finished sentences to TTS as they stream. The very first chunk may end at
                    # a comma once it is long enough, so the voice starts sooner.
                    if not in_think and not in_tool and _CLAUSE_END.search(token):
                        is_sentence_end = any(p in token for p in ".!?।\n")
                        first_chunk = not spoken_any and len(sentence_buffer) >= 40
                        if is_sentence_end or first_chunk:
                            clean_sentence = voice_engine.sanitize_text_for_tts(sentence_buffer)
                            if clean_sentence and len(clean_sentence.strip()) > 3:
                                if held is not None:
                                    held.append(clean_sentence.strip())
                                else:
                                    await sentence_queue.put(clean_sentence.strip())
                                sentence_buffer = ""
                                spoken_any = True

                # Finish TTS with remaining buffer
                if sentence_buffer.strip():
                    clean_sentence = voice_engine.sanitize_text_for_tts(sentence_buffer)
                    if clean_sentence and len(clean_sentence.strip()) > 3:
                        (held.append if held is not None else sentence_queue.put_nowait)(clean_sentence.strip())
                full_response = tool_registry.normalize_calls(full_response)
                no_tool = held is not None and iteration < max_iterations and not tool_registry.has_call(full_response)
                guessed = no_tool and answered_from_head(intent, full_response)
                empty_claim = guessed or (no_tool and verifier.false_claim(strip_emotion_tags(full_response)))
                if empty_claim and nudges >= 2:
                    # It keeps insisting. Say what is true instead.
                    logger.warning("claim_withdrawn", reply=full_response[:100])
                    empty_claim = False
                    if guessed:
                        full_response += ("\n\n(കണക്ക് ഞാൻ പരിശോധിച്ചിട്ടില്ല.)" if is_malayalam else "\n\n(I haven't checked that figure.)")
                    else:
                        full_response = ("ക്ഷമിക്കണം, അത് ചെയ്യാൻ കഴിഞ്ഞില്ല. ഒന്നുകൂടി വേറെ രീതിയിൽ പറയാമോ?" if is_malayalam else
                                         "Sorry, I haven't managed to do that. Could you ask again in a slightly different way?")
                    held = [voice_engine.sanitize_text_for_tts(full_response)]
                for sentence in [] if empty_claim else held or []:
                    sentence_queue.put_nowait(sentence)
                await sentence_queue.put(None)

                # Append the AI's response to history
                messages.append({"role": "assistant", "content": full_response})

                if empty_claim:
                    nudges += 1
                    logger.warning("claimed_without_doing", reply=full_response[:100])
                    messages.append({"role": "user", "content": (
                        "You worked that figure out yourself, and you are often wrong at arithmetic. Get it from a tool now: "
                        "<CALC>expression</CALC>, or the tool the user asked for." if guessed else
                        "You said that was done, but you called no tool, so nothing has happened. Reply with only the tool tag for the first step now. "
                        "If no tool can do it, tell the user plainly that you haven't done it.")})
                    continue

                # Process any tools the AI tried to use (none on the answer-only final step)
                if iteration < max_iterations:
                    final_text, tool_executed = await tool_registry.process_response(full_response, done=done_calls)
                else:
                    # Never show a raw tool call as the answer
                    final_text, tool_executed = full_response, False
                    if tool_registry.has_call(full_response):
                        final_text = tool_registry.without_calls(strip_emotion_tags(full_response)) or \
                            (f"Here's the result: {last_result[:600]}" if last_result else
                             "I couldn't finish that. Try asking again in a slightly different way.")
                
                ran_tool = ran_tool or tool_executed
                if tool_executed:
                    system_result = final_text.replace(full_response, "").strip()
                    # Older observations shrink so a long task still fits the token allowance
                    for old in messages[len(self.history) + 2:]:
                        if old["role"] == "system" and len(old["content"]) > 1500:
                            old["content"] = old["content"][:1400] + "\n…[clipped]"
                    limit = settings.AGENT_OBSERVATION_CHARS
                    observation = system_result if len(system_result) <= limit else (
                        system_result[:limit] + f"\n…[{len(system_result) - limit} more characters clipped]")
                    worked = re.findall(r"\[System Result: (.*?)\](?=\s*(?:\[System |$))", system_result, re.DOTALL)
                    last_result = tool_registry.without_calls(worked[-1]) if worked else last_result
                    # The same calls again bring nothing new (keys and scrolling are repeated on purpose)
                    calls = {c for c in tool_registry.calls_in(full_response) if c[0] not in ("DESKTOP", "WEBAGENT", "BROWSE")}
                    looping = bool(calls) and calls <= earlier_calls
                    earlier_calls |= calls
                    if looping:
                        iteration = max_iterations - 1
                    last_step = iteration >= max_iterations - 1
                    next_move = (
                        "This is your final step: no more tools. Tell the user the outcome."
                        if last_step else
                        "If these results complete the task, answer now without calling anything again. If it needs another "
                        "step, call the next tool. If a tool failed, try another approach."
                    )
                    if "[System Error:" in system_result:
                        next_move += (" Never fill in a missing result yourself: a figure or fact the failed tool should have "
                                      "given must come from another tool, or you tell the user you couldn't get it.")
                    messages.append({"role": "system", "content": (
                        f"Observation (step {iteration}): {observation}\n\n{next_move} "
                        "Copy numbers, names, dates and times exactly as they appear in the results; never recalculate or round them. "
                        "Keep it to one or two short sentences. Do not repeat this observation verbatim, "
                        "and never read out file paths, URLs or JSON."
                    )})
                    if last_step:     # models follow this from the user more reliably than from the system
                        messages.append({"role": "user", "content": "Tell me the outcome now, in plain words from the results above. No tool tags."})
                    
                    # Append the tool call and observation to the accumulated text for UI
                    tool_results += f"{system_result}\n\n"
                    accumulated_ui_text += f"{full_response}\n\n{system_result}\n\n"      # already "[System Result: …]"
                    
                    await ws_manager.broadcast_typed("chat_response", {
                        "id": msg_id,
                        "content": strip_emotion_tags(accumulated_ui_text) + "Analyzing output...",
                        "model": target_model,
                        "done": False,
                    })
                    continue
                
                # ── DONE — send final response ──
                # The answer once: what it said on the way there ("Let me check…") would read as saying it twice
                answer = strip_emotion_tags(final_text)
                self._remember(message, answer)
                long_term_memory.observe_turn(message, answer)
                accumulated_ui_text = tool_results + answer
                await ws_manager.broadcast_typed("chat_response", {
                    "id": msg_id,
                    "content": accumulated_ui_text,
                    "reply": strip_emotion_tags(final_text),     # the answer without tool output (phone)
                    "model": target_model,
                    "done": True,
                })
                break
            else:
                # The model was still calling tools on its last allowed step: close the reply anyway,
                # otherwise the UI waits forever on "Analyzing output..."
                accumulated_ui_text = strip_emotion_tags(accumulated_ui_text)
                self._remember(message, accumulated_ui_text)
                await ws_manager.broadcast_typed("chat_response", {
                    "id": msg_id,
                    "content": accumulated_ui_text.rstrip(),
                    "model": target_model,
                    "done": True,
                })

            # Update task as complete and restore UI to standby
            await ws_manager.broadcast_typed("task_update", {
                "id": msg_id,
                "label": message[:60],
                "model": target_model,
                "progress": 100,
                "status": "completed",
            })

        except asyncio.CancelledError:
            logger.info("orchestrator_task_cancelled")
            if tts_task and not tts_task.done():
                tts_task.cancel()
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": "\n\n🛑 *Execution stopped.*",
                "model": target_model,
                "done": True,
            })
            await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
            raise
        except Exception as e:
            logger.error("orchestrator_error", error=str(e))
            if tts_task and not tts_task.done():
                tts_task.cancel()      # left waiting for more text, it would block all later speech
            # Always send done=True on error so frontend doesn't hang
            await ws_manager.broadcast_typed("chat_response", {
                "id": msg_id,
                "content": f"Error: {str(e)}",
                "model": target_model,
                "done": True,
            })
            await ws_manager.broadcast_typed("task_update", {
                "id": msg_id,
                "label": message[:60],
                "model": target_model,
                "progress": 0,
                "status": "failed",
            })
            # Recover the UI state so the input re-enables
            await ws_manager.broadcast_typed("status", {"orb_state": "standby"})
        finally:
            if self.current_task == asyncio.current_task():
                self.current_task = None


# Singleton
orchestrator = Orchestrator()
