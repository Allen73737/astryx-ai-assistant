import { useEffect, useRef, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

interface OwnerData {
  details: Record<string, string>
  documents: { id: string; name: string; added: string; chars: number }[]
  only_me: boolean
  voice: { enrolled: boolean; enrolling: boolean; have: number; need: number; note: string }
  note: string
}

const FIELDS: [key: string, label: string, placeholder: string][] = [
  ['name', 'Full name', 'As it should appear on forms'],
  ['call_me', 'Call me', 'What Astryx says to you'],
  ['phone', 'Phone', ''],
  ['email', 'Email', ''],
  ['city', 'City', ''],
  ['work', 'Work or studies', ''],
  ['skills', 'Skills', 'Python, design, public speaking…'],
  ['links', 'Links', 'LinkedIn, GitHub, portfolio'],
]
const MAX_MB = 8

/** Who Astryx works for: the owner's details, documents such as a résumé, and whose voice it obeys. */
export function OwnerSection(): React.JSX.Element {
  const ws = useJarvisStore((s) => s.ws)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const [data, setData] = useState<OwnerData | null>(null)
  const [draft, setDraft] = useState<Record<string, string>>({})   // only what was changed and not saved yet
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const picker = useRef<HTMLInputElement>(null)

  useEffect(() => {
    if (!ws) return
    const onMsg = (e: MessageEvent): void => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === 'owner_data') {
          setData(msg.payload)
          if (msg.payload.note) {
            setNote(msg.payload.note)
            setBusy(false)
          }
        } else if (msg.type === 'voice_id_status') {
          setData((d) => d && { ...d, voice: msg.payload })
        }
      } catch {
        // not for this panel
      }
    }
    ws.addEventListener('message', onMsg)
    setBusy(false)
    send('owner_get', {})
    return () => ws.removeEventListener('message', onMsg)
  }, [ws, send])

  const upload = (file: File | undefined): void => {
    if (!file) return
    if (file.size > MAX_MB * 2 ** 20) {
      setNote(`That file is over ${MAX_MB} MB.`)
      return
    }
    const reader = new FileReader()
    reader.onerror = () => setNote('That file could not be read.')
    reader.onload = () => {
      setBusy(true)
      setNote(`Reading ${file.name}…`)
      send('owner_file_add', { name: file.name, data: String(reader.result).split(',')[1] ?? '' })
    }
    reader.readAsDataURL(file)
  }

  const voice = data?.voice
  const field = (key: string): { value: string; onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => void } => ({
    value: draft[key] ?? data?.details[key] ?? '',
    onChange: (e) => setDraft({ ...draft, [key]: e.target.value }),
  })

  return (
    <section className="space-y-4 rounded-xl border border-white/[0.07] bg-black/25 p-4">
      <div>
        <h3 className="font-mono text-[11px] tracking-[0.2em] text-[var(--color-astryx-cyan)] uppercase">About you</h3>
        <p className="mt-1 text-[12px] text-white/55">Astryx always remembers this. It stays on this PC; the AI model you use sees it when it answers you.</p>
      </div>

      <form
        className="space-y-3"
        onSubmit={(e) => {
          e.preventDefault()
          send('owner_save', { details: draft })
          setDraft({})
          setData((d) => d && { ...d, details: { ...d.details, ...draft } })
        }}
      >
        <div className="grid grid-cols-[repeat(auto-fit,minmax(200px,1fr))] gap-3">
          {FIELDS.map(([key, label, placeholder]) => (
            <label key={key} className="block text-[12px] text-white/60">
              {label}
              <input {...field(key)} maxLength={300} placeholder={placeholder} disabled={!data} className="ui-input mt-1 w-full" />
            </label>
          ))}
        </div>
        <label className="block text-[12px] text-white/60">
          Anything else
          <textarea {...field('about')} maxLength={1500} rows={3} disabled={!data} className="ui-input mt-1 w-full resize-y"
            placeholder="Goals, family, how you like things done…" />
        </label>
        <button className="ui-btn ui-btn-primary" disabled={!data || Object.keys(draft).length === 0}>Save details</button>
      </form>

      <div className="space-y-2">
        <div className="flex items-center gap-3">
          <span className="flex-1 text-[13px]">Résumé and documents</span>
          <input ref={picker} type="file" accept=".pdf,.docx,.txt,.md" className="hidden"
            onChange={(e) => { upload(e.target.files?.[0]); e.target.value = '' }} />
          <button className="ui-btn" disabled={!data || busy} onClick={() => picker.current?.click()}>{busy ? 'Reading…' : 'Upload'}</button>
        </div>
        {data && data.documents.length === 0 && <p className="text-[12px] text-white/50">None yet. PDF, Word or text, up to {MAX_MB} MB.</p>}
        {data?.documents.map((d) => (
          <div key={d.id} className="flex items-center gap-3 text-[13px]">
            <span className="min-w-0 flex-1 truncate">{d.name}</span>
            <span className="text-[12px] text-white/50">{d.chars < 40 ? 'No text found' : new Date(d.added).toLocaleDateString()}</span>
            <button className="ui-btn ui-btn-danger py-1 text-[12px]" aria-label={`Delete ${d.name}`}
              onClick={() => { if (window.confirm(`Delete ${d.name} and what Astryx learned from it?`)) send('owner_file_delete', { id: d.id }) }}>Delete</button>
          </div>
        ))}
      </div>

      <div className="space-y-2 text-[13px]">
        <div className="flex items-center gap-3">
          <span className="flex-1">
            {voice?.enrolling ? `Listening: ${voice.have} of ${voice.need} sentences` : voice?.enrolled ? 'Astryx knows your voice' : 'Astryx doesn’t know your voice yet, so it obeys anyone'}
          </span>
          {voice?.enrolling
            ? <button className="ui-btn" onClick={() => send('autopilot_voice_cancel', {})}>Cancel</button>
            : <button className={`ui-btn ${voice?.enrolled ? '' : 'ui-btn-primary'}`} disabled={!data} onClick={() => send('autopilot_voice_start', {})}>{voice?.enrolled ? 'Teach again' : 'Teach my voice'}</button>}
        </div>
        {voice?.note && <p className="text-[12px] text-white/65">{voice.note}</p>}
        <label className="flex cursor-pointer items-center gap-2 text-[12px] text-white/65">
          <input type="checkbox" checked={data?.only_me ?? true} disabled={!data} onChange={(e) => send('owner_only_me', { on: e.target.checked })} />
          Only obey my voice, and refuse everyone else’s spoken commands
        </label>
      </div>

      {note && <p role="status" className="text-[12px] text-white/65">{note}</p>}
    </section>
  )
}
