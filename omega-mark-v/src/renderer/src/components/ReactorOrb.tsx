import React, { useEffect, useRef } from 'react'

interface ReactorOrbProps {
  status: string
  audioLevel: number
  onClick: () => void
  size?: number
}

const STATUS_COLORS: Record<string, [string, string]> = {
  idle: ['#00f2fe', '#0284c7'],
  listening: ['#fbbf24', '#ea580c'],
  thinking: ['#60a5fa', '#6366f1'],
  tool: ['#00ffaa', '#059669'],
  swarm: ['#f472b6', '#a855f7'],
  speaking: ['#c084fc', '#7c3aed'],
  offline: ['#ef4444', '#991b1b'],
  connecting: ['#38bdf8', '#0ea5e9']
}

export function ReactorOrb({ status, audioLevel, onClick, size = 84 }: ReactorOrbProps): React.ReactElement {
  const canvasRef = useRef<HTMLCanvasElement | null>(null)
  const levelRef = useRef(audioLevel)
  const statusRef = useRef(status)

  useEffect(() => {
    levelRef.current = audioLevel
  }, [audioLevel])

  useEffect(() => {
    statusRef.current = status
  }, [status])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    const dpr = window.devicePixelRatio || 1
    canvas.width = size * dpr
    canvas.height = size * dpr
    ctx.scale(dpr, dpr)

    let raf = 0
    let t = 0

    const draw = (): void => {
      t += statusRef.current === 'thinking' || statusRef.current === 'swarm' ? 0.045 : statusRef.current === 'tool' ? 0.055 : 0.018
      const lv = Math.min(1, levelRef.current)
      const [c1, c2] = STATUS_COLORS[statusRef.current] || STATUS_COLORS.idle
      const cx = size / 2
      const cy = size / 2
      const rBase = size * 0.34

      ctx.clearRect(0, 0, size, size)

      // Outer radial ambient bloom
      const glowR = rBase * (1.45 + lv * 0.45 + Math.sin(t * 2) * 0.08)
      const bloom = ctx.createRadialGradient(cx, cy, rBase * 0.2, cx, cy, glowR)
      bloom.addColorStop(0, `${c1}55`)
      bloom.addColorStop(0.55, `${c2}22`)
      bloom.addColorStop(1, 'transparent')
      ctx.fillStyle = bloom
      ctx.beginPath()
      ctx.arc(cx, cy, glowR, 0, Math.PI * 2)
      ctx.fill()

      // Outer segmented arc ring
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(t)
      ctx.strokeStyle = c1
      ctx.lineWidth = 2
      ctx.globalAlpha = 0.75
      for (let i = 0; i < 3; i++) {
        const a0 = (i * Math.PI * 2) / 3
        ctx.beginPath()
        ctx.arc(0, 0, rBase * 1.24 + lv * 4, a0, a0 + 1.25)
        ctx.stroke()
      }
      ctx.restore()

      // Middle counter-rotating tick ring
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(-t * 1.35)
      ctx.strokeStyle = c2
      ctx.lineWidth = 1.4
      ctx.globalAlpha = 0.7
      const ticks = 18
      for (let i = 0; i < ticks; i++) {
        const a = (i * Math.PI * 2) / ticks
        const len = i % 3 === 0 ? 5.5 : 2.8
        const rIn = rBase * 0.98
        const rOut = rIn + len + (statusRef.current === 'listening' ? lv * 6 * Math.abs(Math.sin(a * 4 + t * 8)) : 0)
        ctx.beginPath()
        ctx.moveTo(Math.cos(a) * rIn, Math.sin(a) * rIn)
        ctx.lineTo(Math.cos(a) * rOut, Math.sin(a) * rOut)
        ctx.stroke()
      }
      ctx.restore()

      // Speaking / Listening wave ring
      if (statusRef.current === 'speaking' || statusRef.current === 'listening' || statusRef.current === 'swarm') {
        ctx.save()
        ctx.translate(cx, cy)
        ctx.beginPath()
        const pts = 48
        for (let i = 0; i <= pts; i++) {
          const a = (i / pts) * Math.PI * 2
          const amp = statusRef.current === 'listening' ? 2 + lv * 7 : 3 + Math.sin(t * 7 + i) * 1.5
          const rr = rBase * 1.08 + Math.sin(a * 6 + t * 6) * amp
          const x = Math.cos(a) * rr
          const y = Math.sin(a) * rr
          if (i === 0) ctx.moveTo(x, y)
          else ctx.lineTo(x, y)
        }
        ctx.closePath()
        ctx.strokeStyle = `${c1}cc`
        ctx.lineWidth = 1.5
        ctx.stroke()
        ctx.restore()
      }

      // Inner Arc Reactor Core
      const coreR = rBase * (0.64 + lv * 0.14 + Math.sin(t * 3.5) * 0.04)
      const grad = ctx.createRadialGradient(cx - coreR * 0.25, cy - coreR * 0.25, 1, cx, cy, coreR)
      grad.addColorStop(0, '#ffffff')
      grad.addColorStop(0.32, c1)
      grad.addColorStop(1, c2)
      ctx.fillStyle = grad
      ctx.beginPath()
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2)
      ctx.fill()

      // Core triangular Stark glyph
      ctx.save()
      ctx.translate(cx, cy)
      ctx.rotate(t * 0.5)
      ctx.strokeStyle = 'rgba(255,255,255,0.85)'
      ctx.lineWidth = 1.2
      ctx.beginPath()
      for (let i = 0; i < 3; i++) {
        const a = (i * Math.PI * 2) / 3 - Math.PI / 2
        const rr = coreR * 0.55
        if (i === 0) ctx.moveTo(Math.cos(a) * rr, Math.sin(a) * rr)
        else ctx.lineTo(Math.cos(a) * rr, Math.sin(a) * rr)
      }
      ctx.closePath()
      ctx.stroke()
      ctx.restore()

      raf = requestAnimationFrame(draw)
    }

    draw()
    return () => cancelAnimationFrame(raf)
  }, [size])

  return (
    <button
      type="button"
      className={`orb-btn orb-${status}`}
      onClick={onClick}
      title="Click to toggle voice input (Ctrl+Shift+Space)"
      style={{ width: size, height: size }}
    >
      <canvas ref={canvasRef} style={{ width: size, height: size }} />
    </button>
  )
}
