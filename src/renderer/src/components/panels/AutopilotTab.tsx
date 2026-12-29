import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

interface Provider { name: string; label: string; keys_at: string; connected: boolean; model: string; error: string }
interface Phone { connected: boolean; paired: boolean; bot: string; name: string; code: string; error: string }
interface Trigger { id: string; when: string; prompt: string; enabled: boolean; runs: number }
interface UndoEntry { id: string; what: string; at: number; undone: boolean }
interface VoiceIdState { enrolled: boolean; enrolling: boolean; have: number; need: number; note: string }
interface Autopilot {
  note: string
  providers: Provider[]
  phone: Phone
  triggers: Trigger[]
  undo: UndoEntry[]
  macros: { name: string; steps: string[] }[]
  recording: string
  skills: { name: string; what: string; powers: string[] }[]
  voice_id: VoiceIdState
}

/** event → the settings it needs, with an example */
const EVENTS: Record<string, { label: string; fields: string[] }> = {
  file: { label: 'A file appears in a folder', fields: ['Folder, e.g. ~/Downloads', 'Files, e.g. *.pdf'] },
  app_open: { label: 'An app opens', fields: ['App name'] },
  app_close: { label: 'An app closes', fields: ['App name'] },
  email: { label: 'An email arrives', fields: ['Words in the sender or subject'] },
  battery: { label: 'The battery gets low', fields: ['Percent, e.g. 20'] },
  idle: { label: 'You step away', fields: ['Minutes'] },
  back: { label: 'You come back', fields: ['After how many minutes away'] },
  usb: { label: 'A USB drive is plugged in', fields: [] },
  online: { label: 'The internet comes back', fields: [] },
  offline: { label: 'The internet drops', fields: [] }
}

function Section({ title, hint, children }: { title: string; hint: string; children: React.ReactNode }): React.JSX.Element {
  return (
    <section className="space-y-3 rounded-xl border border-white/[0.07] bg-black/25 p-4">
      <div>
        <h3 className="font-mono text-[11px] tracking-[0.2em] text-[var(--color-astryx-cyan)] uppercase">{title}</h3>
        <p className="mt-1 text-[12px] text-white/50">{hint}</p>
      </div>
      {children}
    </section>
  )
}

/** Autopilot — extra AI providers, phone, triggers, undo, taught tasks, self-built tools and voice ID. */
export function AutopilotTab(): React.JSX.Element {
  const ws = useJarvisStore((s) => s.ws)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const [data, setData] = useState<Autopilot | null>(null)
  const [voice, setVoice] = useState<VoiceIdState | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [provider, setProvider] = useState('gemini')
  const [key, setKey] = useState('')
  const [model, setModel] = useState('')
  const [url, setUrl] = useState('')
  const [token, setToken] = useState('')
  const [event, setEvent] = useState('file')
  const [args, setArgs] = useState<string[]>(['', ''])
  const [action, setAction] = useState('')
  const [taskName, setTaskName] = useState('')

  useEffect(() => {
    if (!ws) return
    const onMsg = (e: MessageEvent): void => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === 'autopilot_data') {
          setData(msg.payload)
          setVoice(msg.payload.voice_id)
          setBusy(false)
          if (msg.payload.note) setNote(msg.payload.note)
        } else if (msg.type === 'voice_id_status') {
          setVoice(msg.payload)
          setNote(msg.payload.note)
        } else if (msg.type === 'autopilot_changed' || msg.type === 'macro_status') {
          send('autopilot_get', {})
        }
      } catch {
        // not JSON
      }
    }
    ws.addEventListener('message', onMsg)
    send('autopilot_get', {})
    const id = setInterval(() => send('autopilot_get', {}), 20000)
    return () => { ws.removeEventListener('message', onMsg); clearInterval(id) }
  }, [ws, send])

  const act = (what: string, payload: Record<string, unknown> = {}): void => {
    setBusy(true)
    setNote('')
    send(`autopilot_${what}`, payload)
  }
  if (!data) return <p className="p-4 text-[13px] text-white/50">Loading…</p>
  const chosen = data.providers.find((p) => p.name === provider)

  return (
    <div className="custom-scrollbar h-full space-y-4 overflow-y-auto p-4 text-white/85">
      <p role="status" aria-live="polite" className={`sticky top-0 z-10 rounded-lg px-3 py-2 text-[13px] ${note || busy ? 'border border-white/10 bg-[#0b1118]' : 'sr-only'}`}>
        {busy ? 'Working…' : note}
      </p>

      <Section title="AI providers" hint="Astryx uses Groq. Connect another and it switches when one reaches its limit. What you say then goes to whichever provider answers.">
        <ul className="space-y-1.5 text-[13px]">
          {data.providers.filter((p) => p.connected || p.error).map((p) => (
            <li key={p.name} className="flex items-center gap-2.5">
              <span className={`h-2 w-2 shrink-0 rounded-full ${p.connected ? 'bg-emerald-400' : 'bg-red-400'}`} />
              <span>{p.label}</span>
              <span className="min-w-0 flex-1 truncate font-mono text-[11px] text-white/45">{p.error || p.model}</span>
              <button className="ui-btn py-1 text-[12px]" onClick={() => act('provider_disconnect', { name: p.name })}>Disconnect</button>
            </li>
          ))}
        </ul>
        <form className="space-y-2" onSubmit={(e) => {
          e.preventDefault()
          act('provider_connect', { name: provider, key, url, model })
          setKey('')
        }}>
          <div className="flex gap-2">
            <select aria-label="Provider" className="ui-input" value={provider} onChange={(e) => setProvider(e.target.value)}>
              {data.providers.map((p) => <option key={p.name} value={p.name}>{p.label}</option>)}
            </select>
            <input aria-label="API key" type="password" autoComplete="off" className="ui-input min-w-0 flex-1" placeholder="Paste the API key"
              value={key} onChange={(e) => setKey(e.target.value)} />
            <button className="ui-btn ui-btn-primary" disabled={busy || !key.trim()}>Connect</button>
          </div>
          {provider === 'custom' && (
            <input aria-label="Service address" className="ui-input w-full" placeholder="Address, e.g. https://api.example.com/v1" value={url} onChange={(e) => setUrl(e.target.value)} />
          )}
          <input aria-label="Model (optional)" className="ui-input w-full" placeholder="Model (leave empty to choose automatically)" value={model} onChange={(e) => setModel(e.target.value)} />
          {chosen?.keys_at && <p className="text-[12px] text-white/50">Get a key at <span className="font-mono text-white/75">{chosen.keys_at}</span></p>}
        </form>
      </Section>

      <Section title="Phone" hint="Chat, send voice messages and approve actions from Telegram. Messages pass through Telegram’s servers.">
        {data.phone.paired ? (
          <div className="flex items-center gap-2.5 text-[13px]">
            <span className="h-2 w-2 rounded-full bg-emerald-400" />
            <span className="flex-1">Paired with {data.phone.name || 'your phone'} through @{data.phone.bot}</span>
            <button className="ui-btn py-1 text-[12px]" onClick={() => act('phone_disconnect')}>Disconnect</button>
          </div>
        ) : data.phone.connected ? (
          <div className="space-y-2 text-[13px]">
            {data.phone.code ? (
              <p>Open <span className="font-mono">@{data.phone.bot}</span> in Telegram and send <span className="font-mono text-[18px] tracking-[0.2em] text-white">{data.phone.code}</span></p>
            ) : <p>The code has expired.</p>}
            <div className="flex gap-2">
              <button className="ui-btn text-[12px]" onClick={() => act('phone_code')}>New code</button>
              <button className="ui-btn text-[12px]" onClick={() => act('phone_disconnect')}>Cancel</button>
            </div>
          </div>
        ) : (
          <form className="space-y-2" onSubmit={(e) => { e.preventDefault(); act('phone_connect', { token }); setToken('') }}>
            <p className="text-[12px] text-white/60">In Telegram, message <span className="font-mono">@BotFather</span>, send <span className="font-mono">/newbot</span>, and paste the token it gives you.</p>
            <div className="flex gap-2">
              <input aria-label="Bot token" type="password" autoComplete="off" className="ui-input min-w-0 flex-1" placeholder="123456789:ABC…" value={token} onChange={(e) => setToken(e.target.value)} />
              <button className="ui-btn ui-btn-primary" disabled={busy || !token.trim()}>Connect</button>
            </div>
          </form>
        )}
        {data.phone.error && <p className="text-[12px] text-amber-300">{data.phone.error}</p>}
      </Section>

      <Section title="Triggers" hint="When something happens, Astryx acts. Or just say “when a PDF lands in Downloads, summarise it”.">
        <form className="space-y-2" onSubmit={(e) => {
          e.preventDefault()
          act('trigger_add', { event, args: args.slice(0, EVENTS[event].fields.length), prompt: action })
          setAction('')
        }}>
          <select aria-label="When" className="ui-input w-full" value={event} onChange={(e) => { setEvent(e.target.value); setArgs(['', '']) }}>
            {Object.entries(EVENTS).map(([id, e]) => <option key={id} value={id}>{e.label}</option>)}
          </select>
          {EVENTS[event].fields.map((f, i) => (
            <input key={f} aria-label={f} className="ui-input w-full" placeholder={f} value={args[i]}
              onChange={(e) => setArgs(args.map((a, j) => (j === i ? e.target.value : a)))} />
          ))}
          <div className="flex gap-2">
            <input aria-label="What Astryx should do" className="ui-input min-w-0 flex-1" placeholder="What should Astryx do?" value={action} onChange={(e) => setAction(e.target.value)} />
            <button className="ui-btn ui-btn-primary" disabled={busy || action.trim().length < 3}>Add</button>
          </div>
        </form>
        <ul className="space-y-2">
          {data.triggers.map((t) => (
            <li key={t.id} className={`flex items-center gap-3 text-[13px] ${t.enabled ? '' : 'opacity-50'}`}>
              <span className="min-w-0 flex-1">
                <span className="block">When {t.when}</span>
                <span className="block truncate text-white/55">{t.prompt}{t.runs ? ` · ran ${t.runs}×` : ''}</span>
              </span>
              <button className="ui-btn py-1 text-[12px]" onClick={() => act('trigger_toggle', { id: t.id, enabled: !t.enabled })}>{t.enabled ? 'Pause' : 'Resume'}</button>
              <button className="ui-btn ui-btn-danger py-1 text-[12px]" onClick={() => act('trigger_delete', { id: t.id })}>Delete</button>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Taught tasks" hint="Astryx watches your clicks and typing once, then repeats them. Passwords, banking and private windows are never recorded.">
        {data.recording ? (
          <button className="ui-btn ui-btn-primary" onClick={() => act('macro_stop')}>Stop and save “{data.recording}”</button>
        ) : (
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); act('macro_start', { name: taskName }); setTaskName('') }}>
            <input aria-label="Task name" className="ui-input min-w-0 flex-1" placeholder="Name, e.g. weekly report" value={taskName} onChange={(e) => setTaskName(e.target.value)} />
            <button className="ui-btn ui-btn-primary" disabled={busy || !taskName.trim()}>Watch me</button>
          </form>
        )}
        <ul className="space-y-2">
          {data.macros.map((m) => (
            <li key={m.name} className="text-[13px]">
              <div className="flex items-center gap-3">
                <span className="min-w-0 flex-1 truncate">{m.name}</span>
                <button className="ui-btn py-1 text-[12px]" onClick={() => act('macro_run', { name: m.name })}>Run</button>
                <button className="ui-btn ui-btn-danger py-1 text-[12px]" onClick={() => act('macro_delete', { name: m.name })}>Delete</button>
              </div>
              <details className="text-[12px] text-white/55">
                <summary className="cursor-pointer">{m.steps.length} steps</summary>
                <ol className="mt-1 list-decimal space-y-0.5 pl-5">{m.steps.map((s, i) => <li key={i}>{s}</li>)}</ol>
              </details>
            </li>
          ))}
        </ul>
      </Section>

      <Section title="Undo" hint="Files, reminders, lists, notes, calendar and brightness. Not messages already sent, or things done inside other apps.">
        {data.undo.length === 0 ? <p className="text-[13px] text-white/50">Nothing to undo yet.</p> : (
          <ul className="space-y-1.5">
            {data.undo.map((u) => (
              <li key={u.id} className={`flex items-center gap-3 text-[13px] ${u.undone ? 'opacity-45' : ''}`}>
                <span className="shrink-0 font-mono text-[11px] text-white/45">{new Date(u.at * 1000).toLocaleString([], { weekday: 'short', hour: '2-digit', minute: '2-digit' })}</span>
                <span className="min-w-0 flex-1 truncate">{u.what}</span>
                {u.undone ? <span className="text-[12px] text-white/60">Undone</span>
                  : <button className="ui-btn py-1 text-[12px]" onClick={() => act('undo', { id: u.id })}>Undo</button>}
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Self-built tools" hint="Ask “build yourself a tool that…”. You read and approve the code before it runs.">
        {data.skills.length === 0 ? <p className="text-[13px] text-white/50">None yet.</p> : (
          <ul className="space-y-1.5">
            {data.skills.map((s) => (
              <li key={s.name} className="flex items-center gap-3 text-[13px]">
                <span className="min-w-0 flex-1">
                  <span className="block font-mono">{s.name}</span>
                  <span className="block truncate text-white/55">{s.what}{s.powers.length ? ` · asks each time (${s.powers.join(', ')})` : ''}</span>
                </span>
                <button className="ui-btn ui-btn-danger py-1 text-[12px]" onClick={() => act('skill_delete', { name: s.name })}>Delete</button>
              </li>
            ))}
          </ul>
        )}
      </Section>

      <Section title="Voice ID" hint="Once taught, only your voice can give spoken commands or say “yes” to a risky action. An extra check, not a lock: a recording could fool it.">
        <div className="flex items-center gap-3 text-[13px]">
          <span className={`h-2 w-2 rounded-full ${voice?.enrolled ? 'bg-emerald-400' : 'bg-white/20'}`} />
          <span className="flex-1">{voice?.enrolling ? `Listening: ${voice.have} of ${voice.need} sentences` : voice?.enrolled ? 'Knows your voice' : 'Not set up'}</span>
          {voice?.enrolling
            ? <button className="ui-btn" onClick={() => act('voice_cancel')}>Cancel</button>
            : <button className="ui-btn" disabled={busy} onClick={() => act('voice_start')}>{voice?.enrolled ? 'Teach again' : 'Teach my voice'}</button>}
          {voice?.enrolled && !voice.enrolling && <button className="ui-btn ui-btn-danger" onClick={() => act('voice_forget')}>Forget</button>}
        </div>
      </Section>
    </div>
  )
}
