<div align="center">

<!-- Animated Holographic Banner -->
<img src="https://readme-typing-svg.demolab.com?font=Orbitron&weight=900&size=44&pause=1100&color=00F2FE&center=true&vCenter=true&width=1100&height=130&lines=ASTRYX+OMEGA+%E2%97%88+MARK+V;HYPER-MEMORY+SECOND+BRAIN+ONLINE;56+SOVEREIGN+OS+%26+WEB+TOOLS;LIVE+VISION+%2B+3-AGENT+SWARM+COGNITION;GROQ+120B+%2B+LOCAL+FAILOVER+%E2%9E%A4+UNSTOPPABLE" alt="Astryx Omega Boot Sequence" />

<p align="center">
  <b>Hyper-Intelligent Autonomous Desktop AI with Persistent Second Brain, Live Screen Vision, Multi-Agent Swarm, and Full Windows Sovereignty</b>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/ASTRYX-OMEGA_MARK_V-00f2fe?style=for-the-badge&logo=probot&logoColor=00f2fe" alt="Version" />
  <img src="https://img.shields.io/badge/TOOLS-56_SOVEREIGN_SYSTEMS-00ffaa?style=for-the-badge&logo=windows&logoColor=00ffaa" alt="Tools" />
  <img src="https://img.shields.io/badge/MEMORY-SQLITE_%2B_FTS5_%2B_CHROMA_%2B_GRAPH-a855f7?style=for-the-badge&logo=databricks&logoColor=fff" alt="Memory" />
  <img src="https://img.shields.io/badge/REASONING-GPT--OSS--120B_%2B_SWARM-fbbf24?style=for-the-badge&logo=lightning&logoColor=fbbf24" alt="Reasoning" />
</p>

<p align="center">
  <img src="https://img.shields.io/badge/ELECTRON-39.2-334155?style=flat-square&logo=electron&logoColor=00f2fe" alt="Electron" />
  <img src="https://img.shields.io/badge/REACT-19.2-334155?style=flat-square&logo=react&logoColor=61dafb" alt="React" />
  <img src="https://img.shields.io/badge/FASTAPI-FULL_DUPLEX_WS-334155?style=flat-square&logo=fastapi&logoColor=009688" alt="FastAPI" />
  <img src="https://img.shields.io/badge/VISION-QWEN_3.8_27B-334155?style=flat-square&logo=eye&logoColor=38bdf8" alt="Vision" />
  <img src="https://img.shields.io/badge/STT-WHISPER_LARGE_V3_TURBO-334155?style=flat-square&logo=openai&logoColor=10a37f" alt="STT" />
  <img src="https://img.shields.io/badge/TTS-EDGE_NEURAL_BILINGUAL-334155?style=flat-square&logo=microsoft&logoColor=00a4ef" alt="TTS" />
</p>

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%" alt="Divider" />

</div>

---

## ⚡ WHAT MAKES ASTRYX OMEGA (MARK V) UNSTOPPABLE

Most desktop assistants forget who you are the second you start a new chat, block your event loop, burn tokens, and can't actually see your screen or manage your OS. **Astryx Omega Mark V** fixes every single one of those flaws:

| Upgrade Vector | Mark V Capability |
| :--- | :--- |
| **🧠 Never-Forget Hyper-Memory** | SQLite source-of-truth + **FTS5 BM25 keyword search** + lazy **ChromaDB vector embeddings** + **Reciprocal Rank Fusion (RRF)** + **NetworkX/SQLite Knowledge Graph** + pinned core identity facts injected on every single turn! |
| **🔄 Background Auto-Learning** | Automatically extracts durable facts, preferences, projects, and entity-relation triples after every conversation — no need to say "remember this." |
| **📚 Infinite Thread Continuity** | Persistent multi-session SQLite conversations with full-text cross-chat search (`search_past_chats`) and **automatic rolling episodic compaction** so 500+ message threads never lose context. |
| **⚡ Dynamic Tool Routing** | **56 sovereign tools** routed dynamically per turn (cuts prompt tokens by ~75% while keeping every tool available) + **parallel async tool execution** + smart 429 retry/backoff failover. |
| **🐝 Multi-Agent Swarm Mode** | Commander decomposes hard goals → deploys 3 parallel specialists (live web researcher, architect, critic) → synthesizes one unified, verified master answer. |
| **👁 Live Multimodal Screen Vision** | Captures your monitor (`inspect_screen` or `Ctrl+Shift+S`) and analyzes it via **Qwen 3.8 27B Vision** — plus drag-and-drop images, PDFs, DOCX, XLSX, and code right into the HUD. |
| **🎙 Studio Neural Voice & Barge-In** | **Groq Whisper Large v3 Turbo STT** (lazy local `faster-whisper` fallback) + **8 selectable Edge Neural voices** (JARVIS `Ryan`, FRIDAY `Sonia`, Malayalam `Midhun`/`Sobhana`, etc.) with live rate/pitch, markdown sanitizer, prefetch streaming, and instant stop/interrupt. |
| **🛡 Proactive Sentinel & Live HUD** | Background daemon fires timed **Reminders**, broadcasts live CPU/RAM/Disk/Battery telemetry & sparklines every 6s, warns on hardware anomalies, and drives a **3-column Stark Command Deck** with **4 switchable themes**. |

---

## 🌌 OMEGA ARCHITECTURE

```mermaid
flowchart TD
    classDef ui fill:#071324,stroke:#00f2fe,stroke-width:2px,color:#fff;
    classDef core fill:#16102e,stroke:#a855f7,stroke-width:2px,color:#fff;
    classDef mem fill:#231807,stroke:#fbbf24,stroke-width:2px,color:#fff;
    classDef tool fill:#05241b,stroke:#10b981,stroke-width:2px,color:#fff;

    User([🎙 Voice / ⌨ Text / 📎 Files / Ctrl+Shift+S]) --> HUD[Electron Shell + React 19 Omega Deck<br/>Reactor Orb · Markdown · Memory Vault · Gauges]:::ui
    HUD <==> |Full-Duplex WebSocket + REST :8002| Server[FastAPI Neural Core + Proactive Sentinel]:::core

    Server --> Brain[Astryx Omega Engine<br/>Dynamic Tool Router + Auto-Recall]:::core
    Brain --> Router{Cognitive Mode}:::core
    Router -->|OMEGA / AUTO| G120[openai/gpt-oss-120b]:::core
    Router -->|TURBO / VISION| Q27[qwen/qwen3.8-27b]:::core
    Router -->|SWARM| Swarm[3 Parallel Specialist Agents]:::core
    Router -->|LOCAL| Local[LM Studio / Ollama Offline]:::core

    Brain <==> Memory[(Hyper-Memory Second Brain<br/>SQLite + FTS5 + ChromaDB + Graph + Threads)]:::mem
    Brain <==> Tools[56 Parallel Sovereign Tools<br/>Web · Deep Research · OS · Docs · Vision · Git · Ops]:::tool
    Brain --> Voice[Interruptible Edge Neural TTS + Whisper v3 Turbo STT]:::ui
    Server --> Sentinel[Proactive Sentinel: Reminders & Hardware Alerts]:::tool
```

---

## 🧰 THE 56 SOVEREIGN TOOLS

1. **Web & Deep Research (9):** `search_web`, `deep_research` (parallel multi-query + scraping), `read_webpage` (paginated), `fetch_news` (`feedparser`), `get_weather` (3-day JSON forecast), `get_youtube_transcript`, `open_url`, `download_file`, `http_request`
2. **Hyper-Memory & Knowledge Graph (9):** `add_memory`, `search_memory` (hybrid RRF), `update_memory`, `forget_memory`, `list_memories`, `search_past_chats`, `graph_remember`, `graph_query`, `index_folder`
3. **Execution & Dev (3):** `execute_command` (PowerShell/CMD), `execute_python` (persistent kernel session!), `git_operation`
4. **Files & Office Documents (10):** `read_file` (text/code/PDF/DOCX/XLSX + line ranges), `write_file`, `edit_file` (surgical search-replace), `move_file`, `copy_file`, `delete_file` (safe Recycle Bin via `send2trash`), `create_directory`, `search_files` (glob + `rapidfuzz`), `grep_files`, `list_directory`
5. **OS Telemetry, Processes & Windows (6):** `get_system_info` (CPU/cores/RAM/swap/disks/GPU/battery/net), `list_processes`, `kill_process`, `list_windows` (`win32gui`), `focus_window`, `window_action` (minimize/maximize/restore/close)
6. **Hardware, Vision & Desktop Automation (9):** `control_system` (exact `pycaw` 0–100% volume, `screen-brightness-control`, fuzzy Start Menu app launcher, lock, sleep, recycle bin), `take_screenshot`, `inspect_screen`, `inspect_image`, `get_clipboard`, `set_clipboard`, `type_text`, `click_screen`, `press_hotkey`
7. **Agenda, Time, Math & Vault (10):** `create_task`, `list_tasks`, `complete_task`, `delete_task`, `create_reminder`, `list_reminders`, `delete_reminder`, `get_datetime`, `calculate` (safe AST math), `manage_secret` (Windows Credential Vault, redacted from audit logs)

---

## ⌨️ GLOBAL HOTKEYS & SLASH COMMANDS

| Shortcut / Command | Action |
| :--- | :--- |
| `Ctrl + Space` | Summon / Hide Astryx Omega HUD |
| `Ctrl + Shift + Space` | Summon HUD & Toggle Voice Capture (Whisper v3 Turbo) |
| `Ctrl + Shift + S` | Capture Live Screen & Analyze with Vision AI |
| `/omega <prompt>` | Force deep `gpt-oss-120b` reasoning |
| `/swarm <goal>` | Deploy 3 parallel specialist agents + master synthesis |
| `/turbo <prompt>` | Ultra-fast `qwen/qwen3.8-27b` response |
| `/local <prompt>` | Force offline LM Studio / Ollama |
| `/screen <question>` | Inspect live monitor with Vision AI |
| `/research <topic>` | Multi-query deep web research dossier |

---

## 🚀 QUICK START

```bash
# 1. Clone & configure
git clone https://github.com/Allen73737/astryx-ai-assistant.git
cd astryx-ai-assistant
cp backend/.env.example backend/.env
# Add your GROQ_API_KEY in backend/.env (free at https://console.groq.com)

# 2. Install dependencies
npm install
cd backend
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
cd ..

# 3. Launch (one-click!)
Start_Astryx.bat
```

Or run manually in two terminals: `backend\.venv\Scripts\python.exe backend\main.py` and `npm run dev`.

---

## 🛡 SECURITY & PRIVACY

- **Absolute Path Isolation:** All memories, graphs, threads, and settings persist under `backend/memory_data/` regardless of launch directory.
- **Secret Redaction:** API keys (`gsk_...`, `sk-...`, bearer tokens, passwords) are automatically scrubbed before entering the audit log.
- **Safe Deletion Default:** `delete_file` sends items to the Windows Recycle Bin unless `permanent=true` is explicitly requested.
- **Low-Memory Resilience:** Both `chromadb` and local `faster-whisper` are lazy-loaded; on tight RAM systems, Astryx seamlessly runs in ultra-light SQLite + FTS5 + Graph mode with zero crashes.

---

<div align="center">

<img src="https://raw.githubusercontent.com/andreasbm/readme/master/assets/lines/aqua.png" width="100%" alt="Divider" />

<b>ASTRYX OMEGA (MARK V)</b> • Built by <a href="https://github.com/Allen73737"><b>Allen73737</b></a>

</div>
