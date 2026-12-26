import { useEffect, useRef, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { audioEngine } from '@/utils/AudioEngine'
import { AgentTimeline } from './AgentTimeline'

/* ═══════════════════ MARKDOWN (lightweight, no deps) ═══════════════════ */

function SourceLink({ href, children }: { href: string; children: React.ReactNode }): React.JSX.Element {
  // target=_blank is routed to the user's browser by the main process (setWindowOpenHandler)
  return (
    <a href={href} target="_blank" rel="noreferrer" title={href}
      className="text-[var(--color-astryx-cyan)] underline decoration-[var(--color-astryx-cyan)]/30 underline-offset-2 hover:decoration-[var(--color-astryx-cyan)]">
      {children}
    </a>
  )
}

function parseInline(text: string, keyBase: string): React.ReactNode[] {
  const parts: React.ReactNode[] = []
  // **bold** | `code` | [label](url) | bare url
  const regex = /\*\*(.+?)\*\*|`([^`]+)`|\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)|(https?:\/\/[^\s<>()]+[^\s<>().,;:!?'"])/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = regex.exec(text)) !== null) {
    if (m.index > last) parts.push(text.substring(last, m.index))
    const k = `${keyBase}-${m.index}`
    if (m[1] !== undefined) parts.push(<strong key={k} className="font-semibold text-white">{m[1]}</strong>)
    else if (m[2] !== undefined) parts.push(<code key={k} className="rounded bg-white/10 px-1.5 py-0.5 font-mono text-[0.85em] text-cyan-200">{m[2]}</code>)
    else if (m[3] !== undefined) parts.push(<SourceLink key={k} href={m[4]}>{m[3]}</SourceLink>)
    else parts.push(<SourceLink key={k} href={m[5]}>{m[5].replace(/^https?:\/\/(www\.)?/, '').slice(0, 48)}</SourceLink>)
    last = regex.lastIndex
  }
  if (last < text.length) parts.push(text.substring(last))
  return parts
}

function renderBlocks(text: string, keyBase: string): React.ReactNode[] {
  return text.split('\n').map((line, i) => {
    const t = line.trim()
    const k = `${keyBase}-${i}`
    if (/^#{1,3} /.test(t)) {
      return <p key={k} className="mt-3 mb-1 font-semibold text-white">{parseInline(t.replace(/^#{1,3} /, ''), k)}</p>
    }
    if (/^([-*]|\d+\.) /.test(t)) {
      return (
        <div key={k} className="my-1 flex gap-2 pl-1">
          <span className="select-none text-[var(--color-astryx-cyan)]">•</span>
          <span>{parseInline(t.replace(/^([-*]|\d+\.) /, ''), k)}</span>
        </div>
      )
    }
    if (t === '') return <div key={k} className="h-2" />
    return <p key={k} className="my-0.5">{parseInline(line, k)}</p>
  })
}

function renderMarkdown(text: string): React.ReactNode[] {
  const parts: React.ReactNode[] = []
  const regex = /```(\w*)\n([\s\S]*?)(?:```|$)/g
  let last = 0
  let m: RegExpExecArray | null
  while ((m = regex.exec(text)) !== null) {
    if (m.index > last) parts.push(...renderBlocks(text.substring(last, m.index), `t${last}`))
    const code = m[2]
    parts.push(
      <div key={`code-${m.index}`} className="my-3 overflow-hidden rounded-lg border border-white/10 bg-black/50">
        <div className="flex items-center justify-between border-b border-white/10 px-3 py-1.5 text-[11px] text-white/50">
          <span>{(m[1] || 'code').toLowerCase()}</span>
          <button
            onClick={() => { navigator.clipboard.writeText(code.trim()); audioEngine.playSuccess() }}
            className="cursor-pointer hover:text-white"
          >
            Copy
          </button>
        </div>
        <pre className="overflow-x-auto p-3 font-mono text-xs leading-relaxed text-cyan-50/90"><code>{code}</code></pre>
      </div>
    )
    last = regex.lastIndex
  }
  if (last < text.length) parts.push(...renderBlocks(text.substring(last), `t${last}`))
  return parts
}

/** Splits an assistant message into visible text, hidden reasoning and tool logs. */
export function CleanDialogueText({ content, isStreaming }: { content: string; isStreaming?: boolean }): React.JSX.Element {
  const [showThinking, setShowThinking] = useState(false)
  let text = content || ''
  let thinking = ''

  const think = text.match(/<think>([\s\S]*?)(?:<\/think>|$)/i)
  if (think) {
    thinking = think[1].trim()
    text = text.replace(/<think>[\s\S]*?(?:<\/think>|$)/gi, '')
  }

  const logs: { type: 'result' | 'error'; content: string }[] = []
  const sys = /\[System (Result|Error): ([\s\S]*?)\]/g
  let m: RegExpExecArray | null
  while ((m = sys.exec(content)) !== null) {
    logs.push({ type: m[1].toLowerCase() as 'result' | 'error', content: m[2].trim() })
  }
  text = text
    .replace(/\[System (Result|Error): [\s\S]*?\]/g, '')
    .replace(/<[A-Z_]+>[\s\S]*?(?:<\/[A-Z_]+>|$)/g, '')
    .replace(/Analyzing output\.\.\.$/, '')
    .trim()

  return (
    <div className="w-full space-y-2">
      {thinking && (
        <button
          onClick={() => setShowThinking(!showThinking)}
          className="w-full cursor-pointer rounded-lg border border-white/10 bg-white/[0.03] px-3 py-1.5 text-left text-[11px] text-white/50 hover:text-white/80"
        >
          {showThinking ? 'Hide reasoning' : 'Show reasoning'}
          {showThinking && <pre className="mt-2 whitespace-pre-wrap font-mono text-[11px] text-white/60">{thinking}</pre>}
        </button>
      )}

      {text ? (
        <div className="text-[14px] leading-relaxed text-white/90">{renderMarkdown(text)}</div>
      ) : (
        isStreaming && <TypingDots />
      )}
      {isStreaming && text && <span className="ml-0.5 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-white/70 align-middle" />}

      {logs.map((log, i) => (
        <details key={i} className="rounded-lg border border-white/10 bg-black/30 text-[12px]">
          <summary className={`cursor-pointer select-none px-3 py-1.5 ${log.type === 'error' ? 'text-red-300' : 'text-white/50'}`}>
            {log.type === 'error' ? 'Tool error' : 'Tool output'}
          </summary>
          <pre className="max-h-48 overflow-auto whitespace-pre-wrap border-t border-white/10 px-3 py-2 font-mono text-[11px] text-white/70">
            {log.content}
          </pre>
        </details>
      ))}
    </div>
  )
}

function TypingDots(): React.JSX.Element {
  return (
    <span className="inline-flex gap-1 py-1" aria-label="Thinking">
      {[0, 1, 2].map((i) => (
        <span key={i} className="h-1.5 w-1.5 animate-bounce rounded-full bg-white/60" style={{ animationDelay: `${i * 0.15}s` }} />
      ))}
    </span>
  )
}

const SUGGESTIONS = [
  'Brief me',
  "What's the latest news in tech today?",
  "Summarise the page I'm reading",
  'Open VS Code and Spotify',
  'Engage focus protocol',
  'Run a full system health check',
  "What's the weather today?",
  'Make a cinematic presentation on electric vehicles',
  'Follow Formula 1 in my briefings',
  'ഇന്നത്തെ വാർത്തകൾ പറയൂ',
]

/* ═══════════════════ CONVERSATION VIEW ═══════════════════ */

export function Conversation(): React.JSX.Element {
  const messages = useJarvisStore((s) => s.messages)
  const orbState = useJarvisStore((s) => s.orbState)
  const sendWsMessage = useJarvisStore((s) => s.sendWsMessage)
  const addMessage = useJarvisStore((s) => s.addMessage)
  const scrollRef = useRef<HTMLDivElement>(null)
  const visible = messages.filter((m) => m.role !== 'system')
  const busy = orbState === 'processing' || orbState === 'speaking' || orbState === 'executing'

  const stepCount = useJarvisStore((s) => s.agentSteps.length)

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTop = el.scrollHeight
  }, [messages, stepCount])

  const ask = (text: string): void => {
    addMessage({ id: crypto.randomUUID(), role: 'user', content: text, timestamp: Date.now() })
    sendWsMessage('chat', { message: text })
  }

  if (visible.length === 0) {
    return (
      <div className="flex h-full flex-col items-center justify-center gap-4 px-6 text-center">
        <p className="text-sm text-white/45">Try asking:</p>
        <div className="flex max-w-xl flex-wrap justify-center gap-2">
          {SUGGESTIONS.map((s) => (
            <button
              key={s}
              onClick={() => ask(s)}
              className="cursor-pointer rounded-full border border-white/10 bg-white/[0.04] px-3.5 py-1.5 text-[13px] text-white/70 transition-colors hover:border-white/25 hover:text-white"
            >
              {s}
            </button>
          ))}
        </div>
      </div>
    )
  }

  return (
    <div className="relative flex h-full min-h-0 flex-col">
      <div ref={scrollRef} className="custom-scrollbar flex-1 space-y-4 overflow-y-auto px-2 py-4">
        {visible.map((msg) =>
          msg.role === 'user' ? (
            <div key={msg.id} className="flex justify-end">
              <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl rounded-br-md bg-[var(--color-astryx-cyan)]/15 px-4 py-2.5 text-[14px] leading-relaxed text-white">
                {msg.content}
              </div>
            </div>
          ) : (
            <div key={msg.id} className="group flex justify-start">
              <div className="max-w-[88%] rounded-2xl rounded-bl-md border border-white/[0.07] bg-white/[0.04] px-4 py-3">
                <CleanDialogueText content={msg.content} isStreaming={msg.isStreaming} />
                {!msg.isStreaming && (
                  <div className="mt-1.5 flex gap-3 text-[11px] text-white/30 opacity-0 transition-opacity group-hover:opacity-100">
                    <span>{new Date(msg.timestamp).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}</span>
                    {msg.model && <span>{msg.model}</span>}
                    <button className="cursor-pointer hover:text-white" onClick={() => navigator.clipboard.writeText(msg.content)}>
                      Copy
                    </button>
                  </div>
                )}
              </div>
            </div>
          )
        )}
        <AgentTimeline busy={busy} />
      </div>

      {busy && (
        <button
          onClick={() => { audioEngine.playAlert(); sendWsMessage('stop_execution', {}) }}
          className="absolute bottom-3 left-1/2 -translate-x-1/2 cursor-pointer rounded-full border border-red-400/40 bg-red-950/80 px-4 py-1.5 text-xs text-red-200 hover:border-red-400"
        >
          Stop
        </button>
      )}
    </div>
  )
}
