import { useEffect, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

/** Always visible while Astryx is recording clicks and typing for a taught task (backend core/macros.py). */
export function RecordingBanner(): React.JSX.Element | null {
  const ws = useJarvisStore((s) => s.ws)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const [name, setName] = useState('')

  useEffect(() => {
    if (!ws) return
    const onMsg = (e: MessageEvent): void => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === 'macro_status') setName(msg.payload.recording)
      } catch {
        // not JSON
      }
    }
    ws.addEventListener('message', onMsg)
    return () => ws.removeEventListener('message', onMsg)
  }, [ws])

  if (!name) return null
  return (
    <div role="status" className="fixed top-12 left-1/2 z-[900] flex -translate-x-1/2 items-center gap-3 rounded-full border border-red-400/50 bg-[#1a0b0b] py-1.5 pr-1.5 pl-4 text-[13px] text-white">
      <span className="h-2 w-2 animate-pulse rounded-full bg-red-400" />
      Recording your clicks and typing for “{name}”
      <button className="ui-btn py-1 text-[12px]" onClick={() => send('autopilot_macro_stop', {})}>Stop</button>
    </div>
  )
}
