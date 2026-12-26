import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

const THEMES = ['cyan', 'purple', 'green', 'amber', 'red'] as const
const THEME_SWATCH: Record<(typeof THEMES)[number], string> = {
  cyan: '#00e5ff', purple: '#d946ef', green: '#10b981', amber: '#f59e0b', red: '#ef4444',
}

function Meter({ label, value }: { label: string; value: number }): React.JSX.Element {
  const v = Math.round(value || 0)
  const color = v >= 90 ? 'text-red-300' : v >= 75 ? 'text-amber-300' : 'text-white/55'
  return <span className={`tabular-nums ${color}`}>{label} {v}%</span>
}

function IconButton({ onClick, title, children, active }: {
  onClick: () => void; title: string; children: React.ReactNode; active?: boolean
}): React.JSX.Element {
  return (
    <button
      onClick={onClick}
      title={title}
      aria-label={title}
      className={`titlebar-no-drag flex h-8 min-w-8 cursor-pointer items-center justify-center gap-1.5 rounded-lg px-2 text-[13px] transition-colors ${
        active ? 'bg-white/15 text-white' : 'text-white/60 hover:bg-white/10 hover:text-white'
      }`}
    >
      {children}
    </button>
  )
}

/** Offline → which local model is answering (backend core/local_runtime.py) */
function ModeBadge(): React.JSX.Element | null {
  const online = useJarvisStore((s) => s.online)
  const local = useJarvisStore((s) => s.localModel)
  if (online && local.status !== 'loading' && local.status !== 'ready') return null
  const text = local.status === 'loading' ? 'Loading local model…'
    : local.status === 'ready' ? `${online ? 'Local' : 'Offline'} · ${local.model}`
    : local.status === 'error' ? 'Offline · no local model' : 'Offline'
  const tone = local.status === 'error' ? 'border-red-400/40 text-red-200' : 'border-amber-400/40 text-amber-200'
  return (
    <span className={`hidden max-w-[260px] truncate rounded-full border px-2.5 py-0.5 text-[11.5px] md:inline ${tone}`}
      title={local.detail || 'No internet connection'}>
      {text}
    </span>
  )
}

function JobsBadge(): React.JSX.Element | null {
  const running = useJarvisStore((s) => s.jobs.filter((j) => j.status === 'running').length)
  if (!running) return null
  return (
    <button onClick={() => useJarvisStore.getState().setActiveTab('insights')}
      className="titlebar-no-drag flex cursor-pointer items-center gap-1.5 rounded-full border border-[var(--ui-border)] px-2.5 py-0.5 text-[11.5px] text-white/65 hover:text-white"
      title="Background jobs">
      <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-[var(--color-astryx-cyan)]" />
      {running} job{running > 1 ? 's' : ''} running
    </button>
  )
}

/** Admin mode can only be switched on here (never by chat text) and lapses after 30 minutes */
function AdminShield(): React.JSX.Element {
  const until = useJarvisStore((s) => s.adminUntil)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const connected = useJarvisStore((s) => s.connectionStatus === 'connected')
  const [now, setNow] = useState(Date.now())
  const on = until > now
  useEffect(() => {
    if (connected) send('admin_status', {})
  }, [connected, send])
  useEffect(() => {
    if (!until) return
    const id = setInterval(() => setNow(Date.now()), 15000)
    return () => clearInterval(id)
  }, [until])
  const mins = Math.max(1, Math.ceil((until - now) / 60000))
  return (
    <IconButton
      title={on ? `Admin mode on — ${mins} min left. Click to turn off.` : 'Admin mode off. Click to allow privileged actions for 30 minutes.'}
      active={on}
      onClick={() => {
        setNow(Date.now())
        send('admin_toggle', { on: !on })
      }}
    >
      <svg width="15" height="15" viewBox="0 0 24 24" fill={on ? 'currentColor' : 'none'} stroke="currentColor" strokeWidth="2" strokeLinejoin="round">
        <path d="M12 2 4 5v6c0 5 3.4 9.3 8 11 4.6-1.7 8-6 8-11V5l-8-3Z" />
      </svg>
      {on && <span className="text-[11.5px] tabular-nums text-amber-200">{mins}m</span>}
    </IconButton>
  )
}

export function TopBar(): React.JSX.Element {
  const connectionStatus = useJarvisStore((s) => s.connectionStatus)
  const currentModel = useJarvisStore((s) => s.currentModel)
  const metrics = useJarvisStore((s) => s.metrics)
  const toolsOpen = useJarvisStore((s) => s.toolsOpen)
  const setToolsOpen = useJarvisStore((s) => s.setToolsOpen)
  const activeTheme = useJarvisStore((s) => s.activeTheme)
  const setActiveTheme = useJarvisStore((s) => s.setActiveTheme)

  const dot = connectionStatus === 'connected' ? 'bg-emerald-400' : connectionStatus === 'error' ? 'bg-red-400' : 'bg-amber-400'
  const statusText = connectionStatus === 'connected' ? 'Online' : connectionStatus === 'connecting' ? 'Connecting…' : 'Offline'

  return (
    <header className="titlebar-drag relative z-10 flex h-12 shrink-0 items-center justify-between gap-4 px-4">
      <div className="flex min-w-0 items-center gap-3">
        <span className="font-display text-lg font-semibold tracking-[0.25em] text-white">ASTRYX</span>
        <span className="flex items-center gap-1.5 text-[12px] text-white/55">
          <span className={`h-2 w-2 rounded-full ${dot}`} />
          {statusText}
        </span>
        <ModeBadge />
        {currentModel && <span className="hidden truncate text-[12px] text-white/35 md:inline">{currentModel}</span>}
        <JobsBadge />
      </div>

      <div className="flex items-center gap-1">
        <span className="mr-2 hidden gap-3 text-[12px] lg:flex">
          <Meter label="CPU" value={metrics.cpuUsage} />
          <Meter label="RAM" value={metrics.ramUsage} />
        </span>
        <button
          onClick={() => useJarvisStore.getState().setPaletteOpen(true)}
          title="Command palette (Ctrl+K)"
          className="titlebar-no-drag mr-1 hidden h-8 cursor-pointer items-center gap-2 rounded-lg border border-[var(--ui-border)] px-2.5 text-[12.5px] text-white/45 transition-colors hover:border-[var(--ui-border-strong)] hover:text-white md:flex"
        >
          <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2"><circle cx="11" cy="11" r="7" /><line x1="21" y1="21" x2="16.5" y2="16.5" /></svg>
          Command
          <span className="ui-kbd">Ctrl K</span>
        </button>
        <AdminShield />
        <IconButton
          title={`Theme: ${activeTheme}`}
          onClick={() => setActiveTheme(THEMES[(THEMES.indexOf(activeTheme) + 1) % THEMES.length])}
        >
          <span className="h-3 w-3 rounded-full" style={{ background: THEME_SWATCH[activeTheme] }} />
        </IconButton>
        <IconButton title={toolsOpen ? 'Hide tools' : 'Show tools'} active={toolsOpen} onClick={() => setToolsOpen(!toolsOpen)}>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round">
            <rect x="3" y="3" width="7" height="7" rx="1.5" /><rect x="14" y="3" width="7" height="7" rx="1.5" />
            <rect x="3" y="14" width="7" height="7" rx="1.5" /><rect x="14" y="14" width="7" height="7" rx="1.5" />
          </svg>
          <span className="hidden sm:inline">Tools</span>
        </IconButton>
        <IconButton title="Minimize" onClick={() => window.jarvis?.minimize()}>─</IconButton>
        <IconButton title="Close" onClick={() => window.jarvis?.close()}>✕</IconButton>
      </div>
    </header>
  )
}
