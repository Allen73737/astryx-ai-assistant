import { useEffect } from 'react'
import { AnimatePresence, motion } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'
import { audioEngine } from '@/utils/AudioEngine'

/**
 * Risky actions pause here until the user decides (backend core/approvals.py).
 * Also answerable by saying or typing "yes" / "no". Enter approves, Escape denies.
 */
export function ApprovalDialog(): React.JSX.Element {
  const approvals = useJarvisStore((s) => s.approvals)
  const send = useJarvisStore((s) => s.sendWsMessage)
  const current = approvals[0]

  const answer = (approved: boolean, remember = false): void => {
    if (!current) return
    send('approval_response', { id: current.id, approved, remember })
    useJarvisStore.getState().setApprovals((list) => list.filter((a) => a.id !== current.id))
  }

  useEffect(() => {
    if (!current) return
    audioEngine.playAlert()
    window.jarvis?.showWindow?.()
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === 'Escape') answer(false)
      else if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) answer(true)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.id])

  return (
    <AnimatePresence>
      {current && (
        <motion.div
          className="fixed inset-0 z-[950] flex items-center justify-center bg-black/60 px-4"
          initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} transition={{ duration: 0.12 }}
        >
          <motion.div
            role="alertdialog"
            aria-labelledby="approval-title"
            className="panel-luxury w-full max-w-lg p-5"
            style={{ borderTop: '3px solid #fbbf24' }}
            initial={{ y: 8, scale: 0.98 }} animate={{ y: 0, scale: 1 }} exit={{ y: 8, scale: 0.98 }}
          >
            <p className="ui-eyebrow" style={{ color: '#fbbf24' }}>Approval needed{approvals.length > 1 ? ` · 1 of ${approvals.length}` : ''}</p>
            <h2 id="approval-title" className="mt-1.5 text-[16px] font-semibold text-white">{current.reason}</h2>
            <p className="mt-1 text-[12.5px] text-white/50">Astryx wants to use <span className="font-mono text-white/70">{current.tool}</span>. Nothing happens until you decide.</p>
            <pre className="custom-scrollbar mt-3 max-h-48 overflow-auto rounded-lg border border-[var(--ui-border)] bg-black/40 p-3 font-mono text-[12px] whitespace-pre-wrap text-white/80">{current.detail}</pre>
            <div className="mt-4 flex flex-wrap items-center gap-2">
              <button className="ui-btn ui-btn-primary" onClick={() => answer(true)} autoFocus>Approve</button>
              <button className="ui-btn" onClick={() => answer(false)}>Deny</button>
              {current.can_remember !== false && <button className="ui-btn ml-auto text-[12px]" onClick={() => answer(true, true)} title={`Don't ask again for ${current.tool} until Astryx restarts`}>
                Allow {current.tool} for this session
              </button>}
            </div>
            <p className="mt-3 text-[11.5px] text-white/35">You can also say “yes” or “no”. <span className="ui-kbd">Esc</span> denies.</p>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
