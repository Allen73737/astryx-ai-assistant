import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { useWsEvent } from '@/hooks/useWsEvent'

interface ToolStat { tool: string; calls: number; ok: number; declined: number; failed: number; avg_ms: number; max_ms: number }
interface Insights {
  days: number
  total: number
  success_rate: number | null
  tools: ToolStat[]
  file_index: string
  activity_paused: boolean
}

const secs = (ms: number): string => (ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`)

function Card({ title, children, action }: { title: string; children: React.ReactNode; action?: React.ReactNode }): React.JSX.Element {
  return (
    <section className="ui-card space-y-3 p-4">
      <div className="flex items-center justify-between gap-3">
        <h3 className="ui-eyebrow">{title}</h3>
        {action}
      </div>
      {children}
    </section>
  )
}

/** Insights — the local model, background jobs, file index and how reliably each tool works. */
export function InsightsTab(): React.JSX.Element {
  const send = useJarvisStore((s) => s.sendWsMessage)
  const ws = useJarvisStore((s) => s.ws)
  const jobs = useJarvisStore((s) => s.jobs)
  const local = useJarvisStore((s) => s.localModel)
  const online = useJarvisStore((s) => s.online)
  const [data, setData] = useState<Insights | null>(null)
  const [days, setDays] = useState(7)
  const [openJob, setOpenJob] = useState<string | null>(null)

  useWsEvent<Insights>('insights_data', setData)

  useEffect(() => {
    if (!ws) return
    const refresh = (): void => {
      send('insights_get', { days })
      send('jobs_list', {})
    }
    refresh()
    const id = setInterval(refresh, 20000)
    return () => clearInterval(id)
  }, [ws, send, days])

  return (
    <div className="custom-scrollbar h-full space-y-4 overflow-y-auto p-4 text-white/85">
      <Card
        title="Local model"
        action={local.status === 'ready'
          ? <button className="ui-btn py-1 text-[12px]" onClick={() => send('local_model_release', {})}>Release memory</button>
          : <button className="ui-btn py-1 text-[12px]" disabled={local.status === 'loading'} onClick={() => send('local_model_warm', {})}>
              {local.status === 'loading' ? 'Loading…' : 'Load now'}
            </button>}
      >
        <p className="text-[13px]">
          {local.status === 'ready' ? <>Ready: <span className="text-white">{local.detail}</span></>
            : local.status === 'loading' ? local.detail
            : local.status === 'error' ? <span className="text-red-300">{local.detail}</span>
            : online ? 'Not loaded. Cloud models are answering; a local model loads automatically if the internet drops.'
            : 'Offline. A local model will load with the next request.'}
        </p>
        <p className="text-[12px] text-white/40">
          Picks the best model in ~/.lmstudio/models that fits in free memory and runs it inside Astryx. LM Studio is started
          headless only if a model it lists fits better. Released 10 minutes after the connection returns.
        </p>
      </Card>

      <Card title={`Background jobs${jobs.length ? ` · ${jobs.length}` : ''}`}>
        {jobs.length === 0 ? (
          <p className="text-[13px] text-white/45">None yet. Say “research … in the background and tell me when you’re done”.</p>
        ) : (
          <ul className="space-y-2">
            {jobs.map((j) => (
              <li key={j.id} className="rounded-lg border border-[var(--ui-border)] p-3">
                <div className="flex items-center justify-between gap-3">
                  <button className="min-w-0 cursor-pointer text-left" onClick={() => setOpenJob(openJob === j.id ? null : j.id)}>
                    <p className="truncate text-[13px] text-white">{j.title}</p>
                    <p className="text-[11.5px] text-white/40">
                      <span className={j.status === 'running' ? 'text-[var(--color-astryx-cyan)]' : j.status === 'done' ? 'text-emerald-300' : 'text-red-300'}>
                        {j.status}
                      </span>
                      {' · '}step {j.step} · started {new Date(j.started * 1000).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}
                    </p>
                  </button>
                  {j.status === 'running' && (
                    <button className="ui-btn ui-btn-danger shrink-0 py-1 text-[12px]" onClick={() => send('job_cancel', { id: j.id })}>Cancel</button>
                  )}
                </div>
                {openJob === j.id && j.result && (
                  <p className="mt-2 border-t border-[var(--ui-border)] pt-2 text-[12.5px] whitespace-pre-wrap text-white/70">{j.result}</p>
                )}
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card title="Your data (stays on this PC)">
        <p className="text-[13px]">{data?.file_index ?? '…'}</p>
        <p className="text-[13px] text-white/60">
          Activity memory is {data?.activity_paused ? <span className="text-amber-200">paused</span> : 'on'} — say “pause activity memory” to stop it.
        </p>
      </Card>

      <Card
        title="Tool reliability"
        action={
          <div className="flex gap-1">
            {[1, 7, 30].map((d) => (
              <button key={d} onClick={() => setDays(d)}
                className={`cursor-pointer rounded-md px-2 py-0.5 text-[12px] ${days === d ? 'bg-white/10 text-white' : 'text-white/45 hover:text-white'}`}>
                {d === 1 ? '24 h' : `${d} d`}
              </button>
            ))}
          </div>
        }
      >
        {!data || data.total === 0 ? (
          <p className="text-[13px] text-white/45">No tool calls in this period yet.</p>
        ) : (
          <>
            <div className="flex gap-6">
              <div><p className="text-[22px] font-semibold text-white tabular-nums">{data.total}</p><p className="text-[11.5px] text-white/40">tool calls</p></div>
              <div><p className="text-[22px] font-semibold text-white tabular-nums">{data.success_rate === null ? '—' : `${Math.round(data.success_rate * 100)}%`}</p><p className="text-[11.5px] text-white/40">succeeded</p></div>
            </div>
            <table className="w-full text-left text-[12.5px]">
              <thead className="text-[11.5px] text-white/40">
                <tr><th className="py-1 font-normal">Tool</th><th className="font-normal text-right">Calls</th><th className="font-normal text-right">Failed</th><th className="font-normal text-right">Declined</th><th className="font-normal text-right">Avg</th><th className="font-normal text-right">Slowest</th></tr>
              </thead>
              <tbody className="tabular-nums">
                {data.tools.map((t) => (
                  <tr key={t.tool} className="border-t border-[var(--ui-border)]">
                    <td className="py-1.5 font-mono text-[12px] text-white/80">{t.tool}</td>
                    <td className="text-right">{t.calls}</td>
                    <td className={`text-right ${t.failed ? 'text-red-300' : 'text-white/35'}`}>{t.failed}</td>
                    <td className={`text-right ${t.declined ? 'text-amber-200' : 'text-white/35'}`}>{t.declined}</td>
                    <td className="text-right text-white/60">{secs(t.avg_ms)}</td>
                    <td className="text-right text-white/60">{secs(t.max_ms)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </Card>
    </div>
  )
}
