import { useEffect, useRef } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

/** Calls `handler` with the payload of every backend message of `type` while the component is mounted. */
export function useWsEvent<T = Record<string, unknown>>(type: string, handler: (payload: T) => void): void {
  const ws = useJarvisStore((s) => s.ws)
  const ref = useRef(handler)
  ref.current = handler

  useEffect(() => {
    if (!ws) return
    const onMsg = (e: MessageEvent): void => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === type) ref.current(msg.payload as T)
      } catch {
        // not JSON — ignore
      }
    }
    ws.addEventListener('message', onMsg)
    return () => ws.removeEventListener('message', onMsg)
  }, [ws, type])
}
