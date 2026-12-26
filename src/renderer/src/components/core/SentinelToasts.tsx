import { AnimatePresence, motion } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'

const ACCENT: Record<string, string> = { info: '#34d399', warning: '#fbbf24', critical: '#f87171' }

/** Proactive alerts from the backend Sentinel, stacked top-right under the title bar. */
export function SentinelToasts(): React.JSX.Element {
  const alerts = useJarvisStore((s) => s.sentinelAlerts)
  const dismiss = useJarvisStore((s) => s.dismissSentinelAlert)
  const ask = (text: string): void => {
    const st = useJarvisStore.getState()
    st.addMessage({ id: crypto.randomUUID(), role: 'user', content: text, timestamp: Date.now() })
    st.sendWsMessage('chat', { message: text })
  }

  return (
    <div className="pointer-events-none absolute top-14 right-4 z-[70] flex w-[320px] flex-col gap-2" aria-live="polite">
      <AnimatePresence initial={false}>
        {alerts.map((a) => (
          <motion.div
            key={a.id}
            layout
            initial={{ opacity: 0, x: 24 }}
            animate={{ opacity: 1, x: 0 }}
            exit={{ opacity: 0, x: 24 }}
            transition={{ duration: 0.2 }}
            className="panel-luxury pointer-events-auto p-3.5"
            style={{ borderLeft: `3px solid ${ACCENT[a.level] ?? ACCENT.warning}` }}
            role="status"
          >
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <p className="text-[13px] font-medium text-white">{a.title}</p>
                <p className="mt-0.5 text-[12.5px] leading-snug text-white/65">{a.body}</p>
              </div>
              <button onClick={() => dismiss(a.id)} className="cursor-pointer text-white/40 hover:text-white" aria-label="Dismiss alert">
                ✕
              </button>
            </div>
            {a.level !== 'info' && (
              <button
                onClick={() => { dismiss(a.id); ask('Engage the diagnostics protocol') }}
                className="ui-btn mt-2.5 py-1 text-[12px]"
              >
                Run diagnostics
              </button>
            )}
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  )
}
