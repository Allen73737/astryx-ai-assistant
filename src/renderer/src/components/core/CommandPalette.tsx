import { useEffect, useMemo, useRef, useState } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { useJarvisStore, type RightTab } from '@/stores/jarvis.store'
import { useWsEvent } from '@/hooks/useWsEvent'

interface Command {
  id: string
  group: 'Ask' | 'Protocols' | 'Actions' | 'Panels' | 'Theme'
  title: string
  hint?: string
  keywords?: string
  run: () => void
}

interface ProtocolInfo { name: string; description: string }

const PANELS: { id: RightTab; title: string; keywords: string }[] = [
  { id: 'personal', title: 'Personal', keywords: 'memory routines reminders mail accounts' },
  { id: 'protocols', title: 'Protocols', keywords: 'macros automation sequences' },
  { id: 'autopilot', title: 'Autopilot', keywords: 'triggers undo phone telegram gemini providers skills voice id teach' },
  { id: 'insights', title: 'Insights', keywords: 'stats telemetry jobs local model usage dashboard' },
  { id: 'trackers', title: 'Operations', keywords: 'solver compiler decks iot finance health drone devops' },
  { id: 'diary', title: 'Diary', keywords: 'journal day summary' },
  { id: 'nutrition', title: 'Health', keywords: 'nutrition meals calories food' },
  { id: 'mcp', title: 'MCP servers', keywords: 'model context protocol plugins' },
  { id: 'news', title: 'Daily news', keywords: 'newspaper headlines' },
  { id: 'memory', title: 'Memory graph', keywords: 'knowledge' },
  { id: 'suggestions', title: 'Suggestions', keywords: 'ideas proactive' },
  { id: 'labs', title: 'Labs', keywords: 'experiments features' },
  { id: 'ide', title: 'Antigravity IDE', keywords: 'code editor files git' },
  { id: 'goat', title: 'CR7 GOAT', keywords: 'ronaldo football stats' },
]

const THEMES = ['cyan', 'purple', 'green', 'amber', 'red'] as const

/** Subsequence match: every query character in order. Earlier, tighter matches score higher. */
function score(text: string, query: string): number {
  if (!query) return 1
  const t = text.toLowerCase()
  const q = query.toLowerCase()
  const direct = t.indexOf(q)
  if (direct >= 0) return 1000 - direct
  let ti = 0
  let gaps = 0
  for (const ch of q) {
    const at = t.indexOf(ch, ti)
    if (at < 0) return 0
    gaps += at - ti
    ti = at + 1
  }
  return 500 - gaps
}

/** Ctrl+K: one place to reach every panel, protocol and action — or just ask Astryx. */
export function CommandPalette(): React.JSX.Element {
  const open = useJarvisStore((s) => s.paletteOpen)
  const setOpen = useJarvisStore((s) => s.setPaletteOpen)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const [query, setQuery] = useState('')
  const [active, setActive] = useState(0)
  const [protocols, setProtocols] = useState<ProtocolInfo[]>([])
  const inputRef = useRef<HTMLInputElement>(null)
  const listRef = useRef<HTMLDivElement>(null)

  useWsEvent<{ protocols: ProtocolInfo[] }>('protocols_data', (p) => setProtocols(p.protocols))

  useEffect(() => {
    const onKey = (e: KeyboardEvent): void => {
      if ((e.ctrlKey || e.metaKey) && !e.shiftKey && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen(!useJarvisStore.getState().paletteOpen)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [setOpen])

  useEffect(() => {
    if (!open) return
    setQuery('')
    setActive(0)
    send('protocols_list', {})
    requestAnimationFrame(() => inputRef.current?.focus())
  }, [open, send])

  const commands = useMemo<Command[]>(() => {
    const st = useJarvisStore.getState
    const ask = (text: string): void => {
      st().addMessage({ id: crypto.randomUUID(), role: 'user', content: text, timestamp: Date.now() })
      send('chat', { message: text })
    }
    const list: Command[] = [
      ...protocols.map((p) => ({
        id: `proto-${p.name}`, group: 'Protocols' as const, title: `Engage ${p.name} protocol`, hint: p.description,
        run: () => ask(`Engage the ${p.name} protocol`),
      })),
      { id: 'brief', group: 'Actions', title: 'Brief me', hint: 'Weather, agenda, to-dos, news and markets', run: () => ask('Brief me') },
      { id: 'health', group: 'Actions', title: 'System health report', hint: 'CPU, memory, disks, battery, network', keywords: 'diagnostics sentinel status', run: () => ask('Give me a full system health report') },
      { id: 'screen', group: 'Actions', title: 'Look at my screen', hint: 'Screen-aware help', run: () => ask('Look at my screen and tell me what you see') },
      { id: 'tab', group: 'Actions', title: 'Summarise my current browser tab', hint: 'Reads the page you have open', keywords: 'browser page article chrome edge read', run: () => ask("Summarise the page I'm reading in my browser") },
      { id: 'tabs', group: 'Actions', title: 'What tabs do I have open?', keywords: 'browser windows', run: () => ask('What browser tabs do I have open?') },
      { id: 'news', group: 'Actions', title: "Today's top news", hint: 'Live, dated sources', keywords: 'headlines latest current', run: () => ask("What's the most important news today?") },
      { id: 'today', group: 'Actions', title: 'What did I work on today?', hint: 'From activity memory', keywords: 'activity timeline apps time', run: () => ask('What did I work on today?') },
      { id: 'jobs', group: 'Actions', title: 'Background jobs', keywords: 'tasks running research', run: () => st().setActiveTab('insights') },
      { id: 'local', group: 'Actions', title: 'Load the offline model now', hint: 'Best local model that fits in memory', keywords: 'local offline llm lm studio llama', run: () => send('local_model_warm', {}) },
      { id: 'voice', group: 'Actions', title: 'Start / stop listening', keywords: 'microphone talk', run: () => send('manual_voice_toggle', {}) },
      { id: 'stop', group: 'Actions', title: 'Stop current task', keywords: 'cancel abort', run: () => send('stop_execution', {}) },
      { id: 'voice-settings', group: 'Actions', title: 'Voice settings', keywords: 'tts speech', run: () => st().setVoiceSettingsOpen(true) },
      { id: 'clear', group: 'Actions', title: 'Clear conversation', keywords: 'reset new chat', run: () => st().clearMessages() },
      { id: 'tools', group: 'Actions', title: 'Toggle tools drawer', run: () => st().setToolsOpen(!st().toolsOpen) },
      ...PANELS.map((p) => ({
        id: `panel-${p.id}`, group: 'Panels' as const, title: `Open ${p.title}`, keywords: p.keywords,
        run: () => st().setActiveTab(p.id),
      })),
      ...THEMES.map((t) => ({
        id: `theme-${t}`, group: 'Theme' as const, title: `Theme: ${t}`, keywords: 'color accent',
        run: () => st().setActiveTheme(t),
      })),
    ]
    return list
  }, [protocols, send])

  const results = useMemo(() => {
    const q = query.trim()
    const ranked = commands
      .map((c) => ({ c, s: Math.max(score(c.title, q), score(`${c.keywords ?? ''} ${c.hint ?? ''}`, q) * 0.6) }))
      .filter((r) => r.s > 0)
      .sort((a, b) => b.s - a.s)
      .map((r) => r.c)
    if (!q) return ranked
    const say = (text: string): void => {
      const st = useJarvisStore.getState()
      st.addMessage({ id: crypto.randomUUID(), role: 'user', content: text, timestamp: Date.now() })
      send('chat', { message: text })
    }
    // Short phrases are often an app or site name; anything is searchable on the live web
    if (q.split(/\s+/).length <= 4) {
      ranked.push({ id: 'open-q', group: 'Actions', title: `Open “${q}”`, hint: 'Installed app, Windows tool, folder or website', run: () => say(`open ${q}`) })
    }
    ranked.push({ id: 'web-q', group: 'Actions', title: `Search the live web for “${q}”`, hint: 'Dated sources, cited', run: () => say(`Search the web for the latest on: ${q}`) })
    const askCmd: Command = {
      id: 'ask', group: 'Ask', title: `Ask Astryx: “${q}”`, hint: 'Enter',
      run: () => {
        const st = useJarvisStore.getState()
        st.addMessage({ id: crypto.randomUUID(), role: 'user', content: q, timestamp: Date.now() })
        send('chat', { message: q })
      },
    }
    // A strong command match goes first; otherwise the query is most likely a question
    return ranked.length && score(ranked[0].title, q) >= 900 ? [...ranked, askCmd] : [askCmd, ...ranked]
  }, [commands, query, send])

  useEffect(() => setActive(0), [query])
  useEffect(() => {
    listRef.current?.querySelector(`[data-index="${active}"]`)?.scrollIntoView({ block: 'nearest' })
  }, [active])

  const execute = (c: Command | undefined): void => {
    if (!c) return
    setOpen(false)
    c.run()
  }

  let lastGroup = ''
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="fixed inset-0 z-[900] flex items-start justify-center bg-black/55 px-4 pt-[12vh]"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: 0.12 }}
          onMouseDown={(e) => { if (e.target === e.currentTarget) setOpen(false) }}
        >
          <motion.div
            role="dialog"
            aria-label="Command palette"
            className="panel-luxury flex max-h-[64vh] w-full max-w-xl flex-col"
            initial={{ y: -8, scale: 0.98 }}
            animate={{ y: 0, scale: 1 }}
            exit={{ y: -8, scale: 0.98 }}
            transition={{ duration: 0.15, ease: [0.16, 1, 0.3, 1] }}
          >
            <div className="flex items-center gap-3 border-b border-[var(--ui-border)] px-4">
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="shrink-0 text-white/40">
                <circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.5" y2="16.5" />
              </svg>
              <input
                ref={inputRef}
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Escape') setOpen(false)
                  else if (e.key === 'ArrowDown') { e.preventDefault(); setActive((a) => Math.min(a + 1, results.length - 1)) }
                  else if (e.key === 'ArrowUp') { e.preventDefault(); setActive((a) => Math.max(a - 1, 0)) }
                  else if (e.key === 'Enter') { e.preventDefault(); execute(results[active]) }
                }}
                placeholder="Search commands, protocols, panels — or ask anything"
                className="h-12 flex-1 bg-transparent text-[14px] text-white outline-none placeholder:text-white/35"
                aria-activedescendant={results[active] ? `cmd-${results[active].id}` : undefined}
              />
              <span className="ui-kbd">Esc</span>
            </div>

            <div ref={listRef} className="custom-scrollbar min-h-0 flex-1 overflow-y-auto p-1.5" role="listbox">
              {results.length === 0 && <p className="px-3 py-6 text-center text-[13px] text-white/40">No matches</p>}
              {results.map((c, i) => {
                const header = c.group !== lastGroup ? c.group : null
                lastGroup = c.group
                return (
                  <div key={c.id}>
                    {header && <p className="ui-eyebrow px-3 pt-2.5 pb-1 text-[10.5px] opacity-80">{header}</p>}
                    <button
                      id={`cmd-${c.id}`}
                      data-index={i}
                      role="option"
                      aria-selected={i === active}
                      onMouseMove={() => setActive(i)}
                      onClick={() => execute(c)}
                      className={`flex w-full cursor-pointer items-center justify-between gap-4 rounded-lg px-3 py-2 text-left ${
                        i === active ? 'bg-white/[0.08]' : ''
                      }`}
                    >
                      <span className="min-w-0">
                        <span className="block truncate text-[13.5px] text-white/90">{c.title}</span>
                        {c.hint && c.group !== 'Ask' && <span className="block truncate text-[12px] text-white/40">{c.hint}</span>}
                      </span>
                      {i === active && <span className="ui-kbd shrink-0">↵</span>}
                    </button>
                  </div>
                )
              })}
            </div>

            <div className="flex items-center gap-4 border-t border-[var(--ui-border)] px-4 py-2 text-[11.5px] text-white/35">
              <span><span className="ui-kbd">↑</span> <span className="ui-kbd">↓</span> navigate</span>
              <span><span className="ui-kbd">↵</span> run</span>
              <span className="ml-auto"><span className="ui-kbd">Ctrl</span> <span className="ui-kbd">K</span> toggle</span>
            </div>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
