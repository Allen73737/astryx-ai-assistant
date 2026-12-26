"""Tool catalog — the documentation the model sees, chosen per request.

Sending all ~60 tool descriptions with every message costs ~3,000 tokens; on an 8,000 tokens-per-minute
plan that leaves room for about one message a minute. Each request now carries the everyday tools, the
tools its wording points to, and a one-line index of the rest, which the model can look up with TOOLHELP.
"""

from __future__ import annotations

import re

TOOL_DOCS: dict[str, str] = {
    "APP":
        "<APP>action</APP> (open or close ANY installed software, Store app, Windows tool, Settings page or folder by name, or a known website: open|spotify, open|vs code, discord, close|notepad, list|adobe, find|name — prefer this over <CMD> or <SYSTEM>open)",
    "BROWSE":
        "<BROWSE>action</BROWSE> (the user's web browser: current reads the page in the tab they're looking at — use it for 'this page', 'this article', 'summarise what I'm reading'; read|url reads any page with its publish date; open|site-or-url; search|query|engine (google, youtube, amazon, github, maps, images) opens a search in their browser; tabs lists open windows; history|query|days searches their browsing history)",
    "WEBAGENT":
        "<WEBAGENT>action</WEBAGENT> (operate a real browser window to DO things on websites — search a shop, fill a form, click through a site: open|url, look (numbered elements), click|n, type|n|text, press|Enter, scroll|down, back, read. Always look before clicking; numbers change after every page change. Purchases, sends and submits ask the user for approval automatically)",
    "JOB":
        "<JOB>start|task</JOB> (hand a long task to a background agent that keeps working while you chat and reports back — use when the user says 'in the background', 'let me know when done', or for multi-source research/writing that takes many steps; list; cancel|id)",
    "FILES":
        "<FILES>search|query</FILES> (search INSIDE the user's documents, PDFs, Word/PowerPoint files, notes and code in Documents/Desktop/Downloads; status; reindex)",
    "ACTIVITY":
        "<ACTIVITY>action</ACTIVITY> (what the user was doing on their computer: day|today/yesterday/tuesday/2026-11-10, search|window or file name)",
    "HISTORY":
        "<HISTORY>action</HISTORY> (past conversations with the user: search|query, recent|days — use for 'what did we discuss/decide about…')",
    "HOME":
        "<HOME>action</HOME> (Home Assistant smart home: list|filter, on|name, off|name, toggle|name, set|name|value, scene|name, state|name)",
    "MCP":
        "<MCP>action</MCP> (Model Context Protocol servers: call|server|tool|{json}, tools, list)",
    "CMD":
        "<CMD>shell command</CMD>",
    "WEB":
        "<WEB>url</WEB>",
    "FILE":
        "<FILE>path|content</FILE>",
    "FILEMANAGE":
        "<FILEMANAGE>action|arg1|arg2...</FILEMANAGE> (actions: find|dir|pattern, copy|src|dst, move|src|dst, delete|path, zip|src|zip_path, unzip|zip_path|dst)",
    "SEARCH":
        "<SEARCH>query</SEARCH>",
    "PYTHON":
        "<PYTHON>code</PYTHON>",
    "NEWS":
        "<NEWS>topic</NEWS>",
    "SYSTEM":
        "<SYSTEM>action|target</SYSTEM> (actions: mute, unmute, open|app, close|app, lock, wifi|on/off/status, bluetooth|on/off/status, brightness|0-100/status, schedule|create/delete/run/list|task_name|command|type|time)",
    "WEATHER":
        "<WEATHER>now</WEATHER> (where the user is) or <WEATHER>Kochi</WEATHER> (any place, in English): now + 3-day outlook",
    "MEMORY":
        "<MEMORY>action</MEMORY> (long-term memory about the user — store|fact, retrieve|query, forget|fact, list. Relevant memories are already in your context; store only when the user tells you something lasting)",
    "ROUTINE":
        "<ROUTINE>action</ROUTINE> (ALL reminders, alarms and recurring tasks — they survive restarts and show a desktop notification: add|when|what|task-or-reminder — e.g. add|every weekday at 8am|Brief me|task, add|tomorrow at 6pm|Call mom|reminder, add|in 20 minutes|Take the pizza out|reminder; list; delete|id; pause|id; resume|id)",
    "CALENDAR":
        "<CALENDAR>action</CALENDAR> (today; upcoming|days; add|title|when|minutes|location e.g. add|Dentist|friday 4pm|30; delete|title)",
    "MAIL":
        "<MAIL>action</MAIL> (triage = unread email summarised by importance; unread; search|query; draft|to@address|subject|body stages an email — it is NEVER sent until the user says 'send it')",
    "SCREEN":
        "<SCREEN>question</SCREEN> (look at the user's screen when they ask about what they're seeing or working on)",
    "TRANSLATE":
        "<TRANSLATE>text|lang</TRANSLATE>",
    "MARKET":
        "<MARKET>TSLA</MARKET>",
    "TASKMGR":
        "<TASKMGR>list</TASKMGR> or <TASKMGR>kill|name</TASKMGR>",
    "CLIPBOARD":
        "<CLIPBOARD>read</CLIPBOARD> or <CLIPBOARD>write|text</CLIPBOARD>",
    "SPEEDTEST":
        "<SPEEDTEST>run</SPEEDTEST>",
    "WINDOWS":
        "<WINDOWS>query</WINDOWS>",
    "PPT":
        "<PPT>action</PPT> (actions: generate|topic|slide_count|||instructions|design creates animated slides in desktop PowerPoint with Unsplash photos — design is one of hud (Iron-Man holographic), editorial (magazine), swiss (corporate grid), cinematic (film-title, photo-led), brutal (bold neo-brutalist), mesh (vivid keynote gradient), aurora (glass); leave empty to auto-pick from the topic, e.g. generate|Kerala tourism|8|||focus on monsoon season|cinematic; learn crawls 8+ social media platforms for modern trends, status checks current trend data)",
    "PPT_MERGE":
        "<PPT_MERGE>path1|path2</PPT_MERGE> (intelligently merges two PPT files by analyzing them and generating a cinematic bridge slide, forcing PPT1's design onto PPT2)",
    "TRENDS":
        "<TRENDS>action</TRENDS> (actions: crawl scans Reddit/YouTube/Twitter/Instagram/Threads/Pinterest/Dribbble/Behance for latest design trends, status checks trend intelligence state, styles returns current design rules)",
    "COMPILER":
        "<COMPILER>question|language</COMPILER> (AI Code Explainer: generates code from your question, then explains it line-by-line, block-by-block, and gives a full summary. Use 'explain|code|language' to explain existing code. Examples: 'Write a function to sort a list|python', 'explain|def f(): pass|javascript')",
    "GIT":
        "<GIT>action|args|repo_path</GIT> (actions: status, log, branch, init, add, commit, push, pull, clone, checkout)",
    "DOCKER":
        "<DOCKER>action|args</DOCKER> (actions: ps, images, run, stop, rm, rmi, build)",
    "RESEARCH":
        "<RESEARCH>query</RESEARCH> (deep multi-source web research report)",
    "TODO":
        "<TODO>action|task</TODO> (actions: add, list, complete, delete)",
    "NOTES":
        "<NOTES>action|title|content</NOTES> (actions: save, read, list, delete)",
    "IOT":
        "<IOT>action|device_id|value</IOT> (actions: add, list, toggle, set, delete. Value format for add: 'type|endpoint')",
    "FINANCE":
        "<FINANCE>action|args</FINANCE> (actions: add_expense|amount|category|desc, list_expenses, budget_summary, add_crypto|symbol|amount, list_portfolio, clear)",
    "HEALTH":
        "<HEALTH>action|args</HEALTH> (actions: log_workout|activity|duration|calories, log_water|amount_ml, log_medication|name|time, list, clear)",
    "AGENT":
        "<AGENT>task</AGENT> (runs autonomous multi-agent task execution)",
    "AVATAR":
        "<AVATAR>state</AVATAR> (updates avatar: talking, thinking, listening, idle)",
    "ROBOTICS":
        "<ROBOTICS>device|action|params</ROBOTICS> (drone simulator actions: takeoff, land, fly_to|x|y|z)",
    "PROACTIVE":
        "<PROACTIVE>check</PROACTIVE> (gives proactive system suggestions)",
    "ANALYST":
        "<ANALYST>domain|question</ANALYST> (Personal Data Analyst: queries FINANCE, HEALTH, TODO, NOTES, IOT databases with natural language. Domains: all, finance, health, todo, notes, iot. Example: 'all|Show me my spending trends')",
    "REVIEW":
        "<REVIEW>action|data|lang</REVIEW> (Automated Code Reviewer: reviews code for bugs, security issues, performance problems. Actions: 'git' for git diff, 'file|path' for a file, 'code|code|lang' for a snippet. Returns severity-scored feedback with fix suggestions)",
    "DASH":
        "<DASH>description|refresh_seconds</DASH> (Live Dashboard Generator: creates an interactive HTML dashboard with charts, KPI cards, and auto-refresh based on your description. Opens in your browser. Example: 'System performance with CPU and RAM charts|15')",
    "DEBATE":
        "<DEBATE>question|personas|rounds</DEBATE> (Multi-Agent Debate Arena: spawns AI agents with different personas — Optimist, Skeptic, Strategist, Pragmatist — to debate your question. Custom personas: 'question|Opt,Skeptic,Eng|2'. Returns transcript and synthesized conclusion)",
    "MEETING":
        "<MEETING>action|...</MEETING> (Smart Meeting Transcript: 'transcribe|seconds' to record, 'summarize|title|transcript' to get structured summary with action items, decisions, key quotes)",
    "WORKFLOW":
        "<WORKFLOW>build|description</WORKFLOW> (Visual Workflow Builder: converts 'Every morning check weather, read emails, summarize todos' into structured workflow steps with triggers, actions, visual diagram. Actions: build|desc, run|path, list)",
    "KNOWLEDGE":
        "<KNOWLEDGE>action|query|depth</KNOWLEDGE> (Knowledge Graph Explorer: explores ASTRYX's memory and graph DB. Actions: 'explore|query|depth' for graph visualization data, 'search|query' for memory connections, 'status' for DB health)",
    "IMAGEN":
        "<IMAGEN>description|style|width|height</IMAGEN> (AI Image Generator: creates images from text. Styles: digital-art, cyberpunk, minimalist, cinematic. Falls back to SVG or curated imagery. Actions: 'list' to see generated images)",
    "NEWSLETTER":
        "<NEWSLETTER>topic|include_analysis</NEWSLETTER> (Smart Newsletter Composer: compiles personalized HTML newsletter from news + personal data analysis. Opens in browser automatically. Example: 'AI and technology|true')",
    "BRIEFING":
        "<BRIEFING>action</BRIEFING> (Personal Curator — the user's own briefing and interest profile. Actions: today (weather, agenda, to-dos, news curated to their interests, markets, a suggestion), interests (what you know they care about), follow|topic, unfollow|topic, tickers|AAPL,TSLA, time|07:30 sets the daily briefing time. Use it whenever the user asks what's going on for them, what to read, or to track a topic)",
    "PREDICT":
        "<PREDICT>analyze|domain|days</PREDICT> (Trend Analyzer & Predictor: analyzes trends and predicts future developments. Actions: 'analyze|domain|days' for predictions, 'signals|domain1,domain2' for emerging weak signals, 'status' for trend health)",
    "PROTOCOL":
        "<PROTOCOL>action</PROTOCOL> (named multi-step macros the user can trigger by voice — 'engage focus protocol'. Actions: run|name, list, show|name, delete|name, create|name|TAG: content;;TAG: content;;say: text — each step is a tool call written as 'TAG: content'. Built in: focus, morning, wind-down, diagnostics, presentation, lockdown)",
    "SENTINEL":
        "<SENTINEL>report</SENTINEL> (live system health sweep: CPU, memory, disks, battery, network, heaviest processes and a verdict; 'status' for recent proactive alerts)",
}

TOOL_DOCS |= {
    "CALC":
        "<CALC>expression</CALC> (exact arithmetic: + - * / ** sqrt() round() avg() etc. Always use it for sums, percentages, "
        "interest and conversions; never work figures out yourself)",
    "DESKTOP":
        "<DESKTOP>action</DESKTOP> (operate any Windows program with mouse and keyboard: windows, look|window name (numbers its "
        "controls), click|n, double|n, right|n, type|n|text (type|0|text types at the cursor), keys|ctrl+s, scroll|down, read, "
        "wait|seconds. Look first; every action returns fresh numbers, so use the newest. Prefer keyboard shortcuts when you know "
        "them. For websites use WEBAGENT. Risky clicks ask the user by themselves)",
    "LEARN":
        "<LEARN>action</LEARN> (tasks the user teaches by doing: start|name begins watching, stop saves, run|name repeats it, "
        "run|name|old text=>new text repeats it typing something different, show|name, list, delete|name)",
    "SKILL":
        "<SKILL>action</SKILL> (build yourself a new tool when none fits, for something that will be needed again: "
        "create|short_name|exactly what it does and its input fields separated by |; run|name|input; list; show|name; delete|name)",
    "TRIGGER":
        "<TRIGGER>action</TRIGGER> (WHEN something happens DO something; for times use ROUTINE: add|file|folder|pattern|what to do in plain words e.g. "
        "add|file|~/Downloads|*.pdf|Summarise the new PDF; add|app_open|name|do; add|app_close|name|do; add|email|words in sender or "
        "subject|do; add|battery|20|do; add|idle|minutes|do; add|back|minutes away|do; add|usb|do; add|online|do; add|offline|do; "
        "list; delete|id; pause|id; resume|id)",
    "UNDO":
        "<UNDO>last</UNDO> (reverse everything the previous request changed: files, reminders, triggers, to-dos, notes, calendar, "
        "expenses, brightness; or list, or an id from the list)",
    "PHONE":
        "<PHONE>action</PHONE> (the user's phone, through Telegram: send|text, screenshot, file|path)",
}

# Useful in almost any conversation, so always described
CORE_TOOLS = ("APP", "CALC", "SEARCH", "BROWSE", "CMD", "FILE", "SYSTEM", "ROUTINE", "MEMORY", "FILES")

# English wording that points to a tool (Malayalam is matched through its English translation)
_HINTS: dict[str, str] = {
    "WEBAGENT": r"website|web ?page|fill|form|click|book|order|shop|cart|amazon|flipkart|sign ?in|log ?in",
    "JOB": r"background|let me know when|report|research|while i",
    "ACTIVITY": r"what was i|what did i (?:do|work)|working on|yesterday|screen ?time",
    "HISTORY": r"we (?:discuss|talk|decide|said)\w*|last time|earlier|previous(?:ly)?|conversation",
    "HOME": r"lights?|lamp|fan|thermostat|smart home|home assistant|\bac\b|plug",
    "MCP": r"mcp|server",
    "PYTHON": r"python|calculat\w*|comput\w*|script|plot|csv|data",
    "FILEMANAGE": r"files?|folders?|zip|unzip|copy|move|rename|delete|organi[sz]e|clean",
    "NEWS": r"news|headlines?",
    "WEATHER": r"weather|rain\w*|temperature|forecast|climate|umbrella",
    "CALENDAR": r"calendar|meetings?|appointments?|events?|agenda|schedule",
    "MAIL": r"e?-?mails?|inbox|gmail|unread",
    "SCREEN": r"screen|looking at|what do you see|this error",
    "TRANSLATE": r"translat\w*|in (?:hindi|tamil|malayalam|french|spanish|arabic)",
    "MARKET": r"stocks?|shares?|market|nifty|sensex",
    "TASKMGR": r"process\w*|task manager|kill|slow|cpu|ram|memory usage",
    "CLIPBOARD": r"clipboard|copied|paste",
    "SPEEDTEST": r"speed ?test|internet speed|bandwidth",
    "WINDOWS": r"windows? (?:open|are)|open windows",
    "PPT": r"ppt|power ?point|presentation|slides?|deck",
    "PPT_MERGE": r"merge.*(?:ppt|presentation|slides?|deck)",
    "TRENDS": r"design trends?|trends?",
    "COMPILER": r"explain.*code|code.*explain|write a (?:function|program)",
    "GIT": r"git|commit|repo(?:sitory)?|branch|push|pull",
    "DOCKER": r"docker|containers?",
    "RESEARCH": r"research|deep dive|in depth|investigate",
    "TODO": r"to-?do|tasks?|checklist|jobs? (?:do i|today)",
    "NOTES": r"notes?|write down|jot",
    "IOT": r"iot|sensor|device",
    "FINANCE": r"expens\w*|spent|spend\w*|budget|portfolio|crypto|money",
    "HEALTH": r"workout|water|medicat\w*|medicine|exercise|health|calories",
    "AGENT": r"agents?|autonomous\w*",
    "AVATAR": r"avatar",
    "ROBOTICS": r"drone|robot\w*",
    "PROACTIVE": r"suggest\w*",
    "DESKTOP": r"excel|word|notepad|paint|photoshop|settings|window|app|program|click|type|press|button|menu|shortcut|whatsapp",
    "LEARN": r"watch me|learn|taught|teach|show you|recording|the (?:usual|same) (?:way|steps)|repeat",
    "SKILL": r"skills?|new tool|build (?:yourself|a tool)|calculat\w*|convert\w*",
    "TRIGGER": r"when(?:ever)?|if|as soon as|every time|triggers?|automatically",
    "UNDO": r"undo|undone|revert|reverse|restore|put (?:it|that|them) back",
    "PHONE": r"(?:my|the) phone|telegram|mobile|send me",
    "ANALYST": r"analy[sz]e my|my (?:spending|data|habits)|insights?",
    "REVIEW": r"review.*code|code.*review|bugs?",
    "DASH": r"dashboard",
    "DEBATE": r"debate|pros and cons|perspectives",
    "MEETING": r"meeting|transcri\w*|minutes",
    "WORKFLOW": r"workflow|automat\w*",
    "KNOWLEDGE": r"knowledge|graph",
    "IMAGEN": r"image|picture|draw|logo|poster|wallpaper|illustrat\w*",
    "NEWSLETTER": r"newsletter",
    "BRIEFING": r"brief\w*|catch me up|follow|interests?|what'?s going on",
    "PREDICT": r"predict\w*|future of",
    "PROTOCOL": r"protocol|mode|engage",
    "SENTINEL": r"diagnos\w*|system health|battery|disk|status report",
}
_HINT_RE = {tag: re.compile(rf"\b(?:{rx})\b", re.IGNORECASE) for tag, rx in _HINTS.items()}
_MAX_EXTRA = 11


def select_tools(*texts: str) -> list[str]:
    """Tags to describe in full; `texts` in priority order (this message first, then recent context)."""
    picked: list[str] = []
    for text in texts:
        for tag, rx in _HINT_RE.items():
            if tag not in picked and rx.search(text or ""):
                picked.append(tag)
    return list(CORE_TOOLS) + picked[:_MAX_EXTRA]


def tools_block(*texts: str) -> str:
    chosen = select_tools(*texts)
    rest = [t for t in TOOL_DOCS if t not in chosen]
    return ("TOOLS — write the XML tag exactly to act:\n" + "\n".join(TOOL_DOCS[t] for t in chosen)
            + "\n\nMORE TOOLS (call <TOOLHELP>NAME</TOOLHELP> to learn the syntax before using one): "
            + ", ".join(rest) + "\n")


async def tool_help(data: str) -> str:
    names = [n.strip().upper() for n in re.split(r"[,|\s]+", data or "") if n.strip()]
    found = [TOOL_DOCS[n] for n in names if n in TOOL_DOCS]
    return "\n".join(found) if found else "Unknown tool. Available: " + ", ".join(TOOL_DOCS)
