import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { useWsEvent } from '@/hooks/useWsEvent'

interface Protocol {
  name: string
  description: string
  steps: string[]
  builtin: boolean
}

/** Tool tags a step can use — shown as a hint; the backend validates against the live registry. */
const EXAMPLE_STEPS = [
  'SYSTEM: open|spotify',
  'SYSTEM: brightness|60',
  'ROUTINE: add|in 45 minutes|Stand up and stretch|reminder',
  'CALENDAR: today',
  'TODO: list',
  'WEATHER: now',
  'SENTINEL: report',
  'say: All set. Let’s get to work.',
]

/**
 * Protocols — named multi-step macros ("engage focus protocol").
 * Built-ins ship with the backend (core/protocols.py); saving one with the same name overrides it.
 */
export function ProtocolsTab(): React.JSX.Element {
  const send = useJarvisStore((s) => s.sendWsMessage)
  const ws = useJarvisStore((s) => s.ws)
  const [items, setItems] = useState<Protocol[]>([])
  const [note, setNote] = useState('')
  const [editing, setEditing] = useState<{ name: string; description: string; steps: string } | null>(null)

  useWsEvent<{ protocols: Protocol[]; note?: string }>('protocols_data', (p) => {
    setItems(p.protocols)
    if (p.note) setNote(p.note)
  })

  useEffect(() => {
    if (ws) send('protocols_list', {})
  }, [ws, send])

  const save = (): void => {
    if (!editing) return
    const steps = editing.steps.split('\n').map((s) => s.trim()).filter(Boolean)
    send('protocol_save', { name: editing.name, description: editing.description, steps })
    setEditing(null)
  }

  return (
    <div className="custom-scrollbar h-full space-y-4 overflow-y-auto p-4 text-white/85">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h2 className="ui-eyebrow">Protocols</h2>
          <p className="mt-1 max-w-md text-[12.5px] text-white/45">
            Say “engage <em>name</em> protocol”, pick one from <span className="ui-kbd">Ctrl K</span>, or run it here.
            Each step is a tool call Astryx performs in order.
          </p>
        </div>
        <button className="ui-btn ui-btn-primary shrink-0" onClick={() => setEditing({ name: '', description: '', steps: '' })}>
          New protocol
        </button>
      </div>

      {note && (
        <p className="ui-card px-3 py-2 text-[12.5px] text-white/70" role="status">
          {note}
          <button className="ml-2 cursor-pointer text-white/40 hover:text-white" onClick={() => setNote('')} aria-label="Dismiss">✕</button>
        </p>
      )}

      {editing && (
        <form
          className="ui-card space-y-3 p-4"
          onSubmit={(e) => { e.preventDefault(); save() }}
        >
          <div className="grid grid-cols-2 gap-3">
            <label className="space-y-1">
              <span className="text-[12px] text-white/50">Name</span>
              <input className="ui-input" required value={editing.name} placeholder="e.g. gym"
                onChange={(e) => setEditing({ ...editing, name: e.target.value })} />
            </label>
            <label className="space-y-1">
              <span className="text-[12px] text-white/50">Description</span>
              <input className="ui-input" value={editing.description} placeholder="What it's for"
                onChange={(e) => setEditing({ ...editing, description: e.target.value })} />
            </label>
          </div>
          <label className="block space-y-1">
            <span className="text-[12px] text-white/50">Steps — one per line, as <code className="font-mono">TAG: content</code> or <code className="font-mono">say: text</code></span>
            <textarea className="ui-input min-h-32 font-mono text-[12.5px]" required value={editing.steps}
              placeholder={EXAMPLE_STEPS.slice(0, 4).join('\n')}
              onChange={(e) => setEditing({ ...editing, steps: e.target.value })} />
          </label>
          <details className="text-[12px] text-white/45">
            <summary className="cursor-pointer select-none hover:text-white/70">Step examples</summary>
            <ul className="mt-2 space-y-1 font-mono text-[11.5px]">
              {EXAMPLE_STEPS.map((s) => (
                <li key={s}>
                  <button type="button" className="cursor-pointer text-left hover:text-white"
                    onClick={() => setEditing({ ...editing, steps: (editing.steps ? editing.steps + '\n' : '') + s })}>
                    + {s}
                  </button>
                </li>
              ))}
            </ul>
          </details>
          <div className="flex justify-end gap-2">
            <button type="button" className="ui-btn" onClick={() => setEditing(null)}>Cancel</button>
            <button type="submit" className="ui-btn ui-btn-primary">Save protocol</button>
          </div>
        </form>
      )}

      <div className="grid gap-3 md:grid-cols-2">
        {items.map((p) => (
          <article key={p.name} className="ui-card flex flex-col p-4">
            <div className="flex items-baseline justify-between gap-2">
              <h3 className="text-[14px] font-semibold text-white capitalize">{p.name.replace(/-/g, ' ')}</h3>
              <span className="text-[11px] text-white/35">{p.builtin ? 'Built in' : 'Custom'} · {p.steps.length} step{p.steps.length === 1 ? '' : 's'}</span>
            </div>
            <p className="mt-1 text-[12.5px] text-white/55">{p.description}</p>
            <ol className="mt-3 flex-1 space-y-1 border-l border-white/10 pl-3">
              {p.steps.map((s, i) => (
                <li key={i} className="truncate font-mono text-[11.5px] text-white/45" title={s}>{s}</li>
              ))}
            </ol>
            <div className="mt-3 flex gap-2">
              <button className="ui-btn ui-btn-primary" onClick={() => send('protocol_run', { name: p.name })}>Engage</button>
              <button className="ui-btn"
                onClick={() => setEditing({ name: p.name, description: p.description, steps: p.steps.join('\n') })}>
                {p.builtin ? 'Customise' : 'Edit'}
              </button>
              {!p.builtin && (
                <button className="ui-btn ui-btn-danger ml-auto" onClick={() => send('protocol_delete', { name: p.name })}>Delete</button>
              )}
            </div>
          </article>
        ))}
      </div>
    </div>
  )
}
