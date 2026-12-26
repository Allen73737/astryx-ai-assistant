import { useEffect, useRef, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

function Bar({ label, value }: { label: string; value: number }): React.JSX.Element {
  const v = Math.max(0, Math.min(100, Math.round(value || 0)))
  return (
    <div className="w-36 space-y-1">
      <div className="flex justify-between text-white/45">
        <span>{label}</span>
        <span className={`tabular-nums ${v >= 90 ? 'text-red-300' : v >= 75 ? 'text-amber-300' : ''}`}>{v}%</span>
      </div>
      <div className="hud-bar"><span style={{ width: `${v}%` }} /></div>
    </div>
  )
}

/**
 * Ambient Iron-Man style HUD around the main view: grid, scan line, screen-corner brackets,
 * a telemetry column (clock, system load, link) and the ways to wake Astryx.
 * Purely decorative — pointer-events are off, and the side columns only show on wide screens.
 */
export function HudFrame(): React.JSX.Element {
  const metrics = useJarvisStore((s) => s.metrics)
  const connected = useJarvisStore((s) => s.connectionStatus === 'connected')
  const orbState = useJarvisStore((s) => s.orbState)
  const [now, setNow] = useState(() => new Date())
  const [flashKey, setFlashKey] = useState(0)
  const prev = useRef(orbState)

  useEffect(() => {
    const id = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(id)
  }, [])

  // Screen-wide wake flash when Astryx comes online
  useEffect(() => {
    if (orbState === 'listening' && prev.current === 'standby') setFlashKey((k) => k + 1)
    prev.current = orbState
  }, [orbState])

  const time = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })
  const date = now.toLocaleDateString([], { weekday: 'long', day: '2-digit', month: 'short', year: 'numeric' })

  return (
    <div className="pointer-events-none absolute inset-0 z-0 overflow-hidden" aria-hidden>
      <div className="hud-grid absolute inset-0" />
      <div className="hud-scan absolute inset-x-0 h-px" />
      <div className="hud-corner hud-corner-tl" />
      <div className="hud-corner hud-corner-tr" />
      <div className="hud-corner hud-corner-bl" />
      <div className="hud-corner hud-corner-br" />
      {flashKey > 0 && <div key={flashKey} className="hud-wake-flash absolute inset-0" />}

      <div className="absolute top-1/2 left-8 hidden -translate-y-1/2 space-y-5 font-mono text-[10px] tracking-[0.15em] uppercase xl:block">
        <div>
          <div className="font-display text-3xl font-semibold tracking-[0.08em] text-white/85 tabular-nums">{time}</div>
          <div className="mt-1 text-white/40">{date}</div>
        </div>
        <div className="space-y-3">
          <Bar label="CPU" value={metrics.cpuUsage} />
          <Bar label="Memory" value={metrics.ramUsage} />
        </div>
        <div className="space-y-1 text-white/40">
          <div>
            Link <span className={connected ? 'text-emerald-300' : 'text-amber-300'}>{connected ? '● secure' : '○ searching'}</span>
          </div>
          <div>Core <span className="text-[var(--color-astryx-cyan)]">{orbState.replace('_', ' ')}</span></div>
        </div>
      </div>

      <div className="absolute top-1/2 right-8 hidden -translate-y-1/2 space-y-2 text-right font-mono text-[10px] tracking-[0.15em] uppercase xl:block">
        <div className="mb-3 text-white/30">Wake protocols</div>
        {[
          ['Voice', '“Hey Astryx”'],
          ['Gesture', 'Double clap'],
          ['Hotkey', 'Ctrl + Alt + A'],
          ['Briefing', '“Brief me”'],
        ].map(([k, v]) => (
          <div key={k} className="flex items-center justify-end gap-3">
            <span className="text-white/35">{k}</span>
            <span className="rounded border border-[var(--color-astryx-cyan)]/30 px-2 py-0.5 text-[var(--color-astryx-cyan)]/85">{v}</span>
          </div>
        ))}
      </div>
    </div>
  )
}
