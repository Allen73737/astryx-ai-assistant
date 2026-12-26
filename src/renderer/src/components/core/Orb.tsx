import { useEffect, useRef, useState } from 'react'
import { useJarvisStore, type OrbState } from '@/stores/jarvis.store'
import { useVoiceStore } from '@/stores/voice.store'
import { resumeAudioContext } from '@/hooks/useVoiceCapture'

const LABELS: Record<OrbState, string> = {
  standby: 'Say “Hey Astryx”, clap twice, or press Ctrl+Alt+A',
  listening: 'Listening…',
  processing: 'Thinking…',
  speaking: 'Speaking…',
  executing: 'Working on it…',
  error: 'Something went wrong',
  model_swap: 'Loading model…',
  ar_mode: 'AR mode',
}

const STATUS_CODE: Record<OrbState, string> = {
  standby: 'STANDBY',
  listening: 'AUDIO LINK ACTIVE',
  processing: 'NEURAL PROCESSING',
  speaking: 'VOICE OUTPUT',
  executing: 'EXECUTING TASK',
  error: 'FAULT DETECTED',
  model_swap: 'LOADING MODEL',
  ar_mode: 'AR TRACKING',
}

// Voice tone → core colour while speaking (neutral keeps the theme colour)
const EMOTION_COLOR: Record<string, string> = {
  warm: '#ffb37a', cheerful: '#ffd166', excited: '#ffe066', playful: '#c084fc', confident: '#38bdf8',
  calm: '#5eead4', serious: '#93c5fd', concerned: '#fb7185', empathetic: '#f9a8d4', apologetic: '#fda4af',
  curious: '#a5f3fc',
}

// Circumferences for stroke-dasharray maths (viewBox 0 0 200 200)
const C = (r: number): number => 2 * Math.PI * r

/**
 * The ASTRYX arc-reactor core — layered SVG rings around the original glowing orb. Every
 * animation is a CSS transform/opacity so the GPU composites it without repainting; the mic
 * level drives the inner ring through a direct style write (store subscription), not re-renders.
 */
export function Orb({ compact = false }: { compact?: boolean }): React.JSX.Element {
  const orbState = useJarvisStore((s) => s.orbState)
  const connected = useJarvisStore((s) => s.connectionStatus === 'connected')
  const sendWsMessage = useJarvisStore((s) => s.sendWsMessage)
  const emotion = useJarvisStore((s) => s.emotion)
  const glowRef = useRef<HTMLDivElement>(null)
  const pulseRingRef = useRef<SVGGElement>(null)
  const prevState = useRef<OrbState>(orbState)
  const [wakeKey, setWakeKey] = useState(0)

  // Mic level → glow + reactive ring
  useEffect(() => {
    const reset = (): void => {
      if (glowRef.current) glowRef.current.style.transform = 'scale(1)'
      if (pulseRingRef.current) pulseRingRef.current.style.transform = 'scale(1)'
    }
    if (orbState !== 'listening') {
      reset()
      return
    }
    const unsub = useVoiceStore.subscribe((s) => {
      const v = Math.min(1, s.volume)
      if (glowRef.current) glowRef.current.style.transform = `scale(${1 + Math.min(0.35, v * 0.6)})`
      if (pulseRingRef.current) pulseRingRef.current.style.transform = `scale(${1 + Math.min(0.12, v * 0.25)})`
    })
    return () => { unsub(); reset() }
  }, [orbState])

  // Power-up shockwave whenever Astryx wakes
  useEffect(() => {
    if (orbState === 'listening' && prevState.current === 'standby') setWakeKey((k) => k + 1)
    prevState.current = orbState
  }, [orbState])

  const size = compact ? 'clamp(5.5rem, 12vh, 8rem)' : 'clamp(9rem, 26vh, 15rem)'
  const label = connected ? LABELS[orbState] : 'Connecting to backend…'
  const stateClass = connected ? orbState : 'offline'
  const toneColor = orbState === 'speaking' ? EMOTION_COLOR[emotion] : undefined
  const toneStyle = toneColor ? ({ '--orb-c': toneColor } as React.CSSProperties) : undefined
  const statusCode = orbState === 'speaking' && emotion !== 'neutral'
    ? `VOICE OUTPUT · ${emotion.toUpperCase()}` : STATUS_CODE[orbState]

  return (
    <div className="flex flex-col items-center gap-4 select-none">
      {/* Margins reserve room for the rings that overflow the core */}
      <div className="relative" style={{ width: size, height: size, margin: `calc(${size} * ${compact ? 0.3 : 0.46}) 0` }}>
        {/* HUD rings extend beyond the core */}
        <svg
          viewBox="0 0 200 200"
          className={`reactor reactor-${stateClass} pointer-events-none absolute ${compact ? 'inset-[-30%]' : 'inset-[-48%]'}`}
          style={{ width: compact ? '160%' : '196%', height: compact ? '160%' : '196%', ...toneStyle }}
          aria-hidden
        >
          <defs>
            <path id="reactor-text-path" d="M 100,100 m -62,0 a 62,62 0 1,1 124,0 a 62,62 0 1,1 -124,0" />
          </defs>

          {/* Outer tick dial */}
          <g className="reactor-spin-slow">
            <circle cx="100" cy="100" r="96" fill="none" stroke="var(--orb-c)" strokeWidth="3"
              strokeDasharray={`0.7 ${C(96) / 72 - 0.7}`} opacity="0.45" />
            <circle cx="100" cy="100" r="96" fill="none" stroke="var(--orb-c)" strokeWidth="6"
              strokeDasharray={`0.9 ${C(96) / 12 - 0.9}`} opacity="0.8" />
          </g>

          {/* Segmented arc ring */}
          <g className="reactor-spin-rev">
            <circle cx="100" cy="100" r="88" fill="none" stroke="var(--orb-c)" strokeWidth="1.6"
              strokeDasharray={`${C(88) * 0.18} ${C(88) * 0.04} ${C(88) * 0.05} ${C(88) * 0.06}`} opacity="0.55" />
          </g>

          <circle cx="100" cy="100" r="80" fill="none" stroke="var(--orb-c)" strokeWidth="0.5" opacity="0.25" />

          {/* Cardinal markers */}
          {[0, 90, 180, 270].map((a) => (
            <line key={a} x1="100" y1="1" x2="100" y2="9" stroke="var(--orb-c)" strokeWidth="1.2" opacity="0.9"
              transform={`rotate(${a} 100 100)`} />
          ))}

          {/* Tri-arc — speeds up while thinking */}
          <g className="reactor-tri">
            <circle cx="100" cy="100" r="74" fill="none" stroke="var(--orb-c)" strokeWidth="3"
              strokeLinecap="round" strokeDasharray={`${C(74) / 3 - 26} 26`} opacity="0.85" />
          </g>

          {/* Mic-reactive ring */}
          <g ref={pulseRingRef} className="reactor-pulse">
            <circle cx="100" cy="100" r="67" fill="none" stroke="var(--orb-c)" strokeWidth="0.8" opacity="0.6" />
          </g>

          {/* Circular telemetry text */}
          {!compact && (
            <g className="reactor-spin-text">
              <text className="reactor-text" fill="var(--orb-c)">
                <textPath href="#reactor-text-path">
                  {`ASTRYX NEURAL CORE  ·  ${connected ? statusCode : 'LINK OFFLINE'}  ·  ASTRYX NEURAL CORE  ·  ${connected ? statusCode : 'LINK OFFLINE'}  ·`}
                </textPath>
              </text>
            </g>
          )}

          {/* Wake shockwave */}
          {wakeKey > 0 && (
            <circle key={wakeKey} className="reactor-shock" cx="100" cy="100" r="60" fill="none"
              stroke="var(--orb-c)" strokeWidth="2" />
          )}
        </svg>

        <button
          onClick={() => { resumeAudioContext(); sendWsMessage('manual_voice_toggle', {}) }}
          className={`orb orb-${stateClass} relative h-full w-full cursor-pointer rounded-full outline-none`}
          style={toneStyle}
          title="Tap to start / stop talking"
          aria-label={label}
        >
          <div ref={glowRef} className="orb-glow absolute inset-[-18%] rounded-full transition-transform duration-100" />
          <div className="orb-ring absolute inset-[-6%] rounded-full" />
          <div className="orb-core absolute inset-0 rounded-full" />
          <div className="orb-hex absolute inset-[14%] rounded-full" />
          <div className="orb-sheen absolute inset-[8%] rounded-full" />
        </button>
      </div>
      <div className="font-display text-[13px] tracking-[0.12em] text-white/60" aria-live="polite">{label}</div>
    </div>
  )
}
