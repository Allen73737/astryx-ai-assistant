import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { OwnerSection } from './OwnerSection'

interface Fact {
  id: number
  text: string
  category: string
  importance: number
  updated_at: string
  source: string
}

interface Routine {
  id: string
  title: string
  prompt: string
  kind: 'task' | 'reminder'
  enabled: boolean
  next_run: string | null
  when: string
}

interface Connections {
  email: string
  calendars: number
  draft: { to: string; subject: string; body: string } | null
}

const CATEGORY_COLOR: Record<string, string> = {
  identity: '#00e5ff', preference: '#a78bfa', relationship: '#f472b6', work: '#fbbf24', goal: '#34d399',
  health: '#f87171', routine: '#60a5fa', date: '#fb923c', episode: '#94a3b8', other: '#cbd5e1',
}

function Section({ title, hint, children }: { title: string; hint?: string; children: React.ReactNode }): React.JSX.Element {
  return (
    <section className="space-y-3 rounded-xl border border-white/[0.07] bg-black/25 p-4">
      <div>
        <h3 className="font-mono text-[11px] tracking-[0.2em] text-[var(--color-astryx-cyan)] uppercase">{title}</h3>
        {hint && <p className="mt-1 text-[12px] text-white/40">{hint}</p>}
      </div>
      {children}
    </section>
  )
}

/**
 * Personal panel — everything Astryx keeps about the user, editable:
 * long-term memory, routines & reminders, and connected accounts (with the pending email draft).
 */
export function PersonalTab(): React.JSX.Element {
  const ws = useJarvisStore((s) => s.ws)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const [facts, setFacts] = useState<Fact[]>([])
  const [routines, setRoutines] = useState<Routine[]>([])
  const [conn, setConn] = useState<Connections | null>(null)
  const [note, setNote] = useState('')
  const [newFact, setNewFact] = useState('')
  const [when, setWhen] = useState('')
  const [what, setWhat] = useState('')
  const [kind, setKind] = useState<'reminder' | 'task'>('reminder')
  const [showEpisodes, setShowEpisodes] = useState(false)

  useEffect(() => {
    if (!ws) return
    const onMsg = (e: MessageEvent): void => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === 'ltm_data') setFacts(msg.payload.facts)
        else if (msg.type === 'routines_data') {
          setRoutines(msg.payload.routines)
          if (msg.payload.note) setNote(msg.payload.note)
        } else if (msg.type === 'connections_data') setConn(msg.payload)
        else if (msg.type === 'chat_response' && msg.payload?.model === 'mail') send('connections_status', {})
      } catch {
        // ignore
      }
    }
    ws.addEventListener('message', onMsg)
    const refresh = (): void => {
      send('ltm_list', {})
      send('routines_list', {})
      send('connections_status', {})
    }
    refresh()
    const id = setInterval(refresh, 30000)
    return () => { ws.removeEventListener('message', onMsg); clearInterval(id) }
  }, [ws, send])

  const durable = facts.filter((f) => f.category !== 'episode')
  const episodes = facts.filter((f) => f.category === 'episode')

  return (
    <div className="custom-scrollbar h-full space-y-4 overflow-y-auto p-4 text-white/85">
      {conn?.draft && (
        <section className="space-y-2 rounded-xl border border-amber-400/40 bg-amber-400/[0.06] p-4">
          <h3 className="font-mono text-[11px] tracking-[0.2em] text-amber-300 uppercase">Email draft — not sent</h3>
          <div className="text-[13px]"><span className="text-white/45">To</span> {conn.draft.to}</div>
          <div className="text-[13px]"><span className="text-white/45">Subject</span> {conn.draft.subject}</div>
          <p className="whitespace-pre-wrap rounded-lg bg-black/30 p-3 text-[13px] text-white/75">{conn.draft.body}</p>
          <div className="flex gap-2">
            <button onClick={() => send('mail_send_confirm', {})} className="cursor-pointer rounded-lg bg-amber-400 px-4 py-1.5 text-[13px] font-medium text-black hover:bg-amber-300">Send</button>
            <button onClick={() => send('mail_cancel', {})} className="cursor-pointer rounded-lg border border-white/15 px-4 py-1.5 text-[13px] text-white/70 hover:bg-white/5">Discard</button>
          </div>
        </section>
      )}

      <OwnerSection />

      <Section title="Long-term memory" hint="What Astryx has learned about you. It learns as you talk; say “remember that…” or “forget…”, or edit here.">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!newFact.trim()) return
            send('ltm_add', { text: newFact.trim() })
            setNewFact('')
          }}
        >
          <input
            value={newFact}
            onChange={(e) => setNewFact(e.target.value)}
            placeholder="Add something to remember, e.g. “The user is vegetarian”"
            className="flex-1 rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-[13px] outline-none placeholder:text-white/25 focus:border-[var(--color-astryx-cyan)]/50"
          />
          <button className="cursor-pointer rounded-lg border border-[var(--color-astryx-cyan)]/40 px-3 text-[13px] text-[var(--color-astryx-cyan)] hover:bg-[var(--color-astryx-cyan)]/10">Add</button>
        </form>
        {durable.length === 0 ? (
          <p className="text-[13px] text-white/35">Nothing stored yet.</p>
        ) : (
          <ul className="space-y-1.5">
            {durable.map((f) => (
              <li key={f.id} className="group flex items-start gap-2.5 rounded-lg px-2 py-1.5 hover:bg-white/[0.04]">
                <span className="mt-1.5 h-2 w-2 shrink-0 rounded-full" style={{ background: CATEGORY_COLOR[f.category] || '#cbd5e1' }} title={f.category} />
                <span className="flex-1 text-[13px] leading-snug">{f.text}</span>
                <span className="shrink-0 font-mono text-[10px] text-white/30 uppercase">{f.category}</span>
                <button
                  onClick={() => send('ltm_delete', { id: f.id })}
                  title="Forget this"
                  className="shrink-0 cursor-pointer px-1 text-white/25 opacity-0 transition-opacity group-hover:opacity-100 hover:text-red-300"
                >✕</button>
              </li>
            ))}
          </ul>
        )}
        {episodes.length > 0 && (
          <div>
            <button onClick={() => setShowEpisodes(!showEpisodes)} className="cursor-pointer text-[12px] text-white/45 hover:text-white/80">
              {showEpisodes ? '▾' : '▸'} Past conversations ({episodes.length})
            </button>
            {showEpisodes && (
              <ul className="mt-2 space-y-1 border-l border-white/10 pl-3">
                {episodes.map((f) => (
                  <li key={f.id} className="group flex gap-2 text-[12px] text-white/55">
                    <span className="flex-1">{f.text}</span>
                    <button onClick={() => send('ltm_delete', { id: f.id })} className="cursor-pointer text-white/25 opacity-0 group-hover:opacity-100 hover:text-red-300">✕</button>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </Section>

      <Section title="Routines & reminders" hint="Runs on its own, spoken + desktop notification. Or just say “every weekday at 8am brief me”.">
        <form
          className="grid grid-cols-[1fr_1.4fr_auto_auto] gap-2"
          onSubmit={(e) => {
            e.preventDefault()
            if (!when.trim() || !what.trim()) return
            send('routine_add', { when: when.trim(), prompt: what.trim(), kind })
            setWhen('')
            setWhat('')
          }}
        >
          <input value={when} onChange={(e) => setWhen(e.target.value)} placeholder="When — “weekdays at 8am”"
            className="rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-[13px] outline-none placeholder:text-white/25 focus:border-[var(--color-astryx-cyan)]/50" />
          <input value={what} onChange={(e) => setWhat(e.target.value)} placeholder={kind === 'reminder' ? 'Remind me to…' : 'Ask Astryx to… “brief me”'}
            className="rounded-lg border border-white/10 bg-black/30 px-3 py-2 text-[13px] outline-none placeholder:text-white/25 focus:border-[var(--color-astryx-cyan)]/50" />
          <select value={kind} onChange={(e) => setKind(e.target.value as 'reminder' | 'task')}
            className="cursor-pointer rounded-lg border border-white/10 bg-black/50 px-2 text-[12px] text-white/75 outline-none">
            <option value="reminder">Reminder</option>
            <option value="task">Task</option>
          </select>
          <button className="cursor-pointer rounded-lg border border-[var(--color-astryx-cyan)]/40 px-3 text-[13px] text-[var(--color-astryx-cyan)] hover:bg-[var(--color-astryx-cyan)]/10">Add</button>
        </form>
        {note && <p className="text-[12px] text-white/55">{note}</p>}
        {routines.length === 0 ? (
          <p className="text-[13px] text-white/35">No routines yet.</p>
        ) : (
          <ul className="space-y-1.5">
            {routines.map((r) => (
              <li key={r.id} className={`flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-white/[0.04] ${r.enabled ? '' : 'opacity-50'}`}>
                <span className="text-base">{r.kind === 'reminder' ? '⏰' : '⚙️'}</span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-[13px]">{r.title}</span>
                  <span className="block font-mono text-[10px] text-white/40">
                    {r.when}{r.next_run && r.enabled ? ` · next ${new Date(r.next_run).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}` : ''}
                  </span>
                </span>
                <button onClick={() => send('routine_toggle', { id: r.id, enabled: !r.enabled })}
                  className="cursor-pointer rounded border border-white/10 px-2 py-0.5 text-[11px] text-white/60 hover:text-white">
                  {r.enabled ? 'Pause' : 'Resume'}
                </button>
                <button onClick={() => send('routine_delete', { id: r.id })} title="Delete"
                  className="cursor-pointer px-1 text-white/30 hover:text-red-300">✕</button>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Connections">
        <div className="space-y-2 text-[13px]">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${conn?.email ? 'bg-emerald-400' : 'bg-white/20'}`} />
            <span className="w-20 text-white/50">Email</span>
            <span>{conn?.email || 'Not connected'}</span>
          </div>
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${conn?.calendars ? 'bg-emerald-400' : 'bg-white/20'}`} />
            <span className="w-20 text-white/50">Calendars</span>
            <span>{conn?.calendars ? `${conn.calendars} feed${conn.calendars > 1 ? 's' : ''} + Astryx calendar` : 'Astryx calendar only'}</span>
          </div>
          {(!conn?.email || !conn?.calendars) && (
            <p className="rounded-lg bg-white/[0.04] p-3 text-[12px] leading-relaxed text-white/50">
              To connect, add to <code className="text-white/70">backend/.env</code> and restart Astryx:<br />
              <code className="text-white/70">JARVIS_EMAIL_ADDRESS</code> + <code className="text-white/70">JARVIS_EMAIL_APP_PASSWORD</code> (Gmail → Google Account → App passwords)<br />
              <code className="text-white/70">JARVIS_CALENDAR_ICS_URLS</code> (Google Calendar → Settings → “Secret address in iCal format”)
            </p>
          )}
        </div>
      </Section>
    </div>
  )
}
