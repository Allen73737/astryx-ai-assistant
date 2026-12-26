import React, { useEffect, useState } from 'react'
import { motion, AnimatePresence } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'

export const DictationOverlay: React.FC = () => {
  const ws = useJarvisStore((s) => s.ws)
  const [dictationState, setDictationState] = useState<'idle' | 'recording' | 'completed'>('idle')
  const [transcribedText, setTranscribedText] = useState('')

  useEffect(() => {
    if (!ws) return

    const handleMessage = (e: MessageEvent) => {
      try {
        const msg = JSON.parse(e.data)
        if (msg.type === 'dictation_status') {
          const state = msg.payload?.state
          if (state === 'recording') {
            setDictationState('recording')
            setTranscribedText('')
          } else if (state === 'completed') {
            setDictationState('completed')
            setTranscribedText(msg.payload?.text || '')
            setTimeout(() => {
              setDictationState('idle')
            }, 3000)
          }
        }
      } catch {}
    }

    ws.addEventListener('message', handleMessage)
    return () => ws.removeEventListener('message', handleMessage)
  }, [ws])

  if (dictationState === 'idle') return null

  return (
    <AnimatePresence>
      <motion.div
        initial={{ opacity: 0, y: -20, scale: 0.95 }}
        animate={{ opacity: 1, y: 0, scale: 1 }}
        exit={{ opacity: 0, y: -20, scale: 0.95 }}
        className="fixed top-8 left-1/2 -translate-x-1/2 z-[999999] pointer-events-none"
      >
        <div className="flex items-center gap-4 px-6 py-3 rounded-2xl bg-slate-950/90 border border-cyan-500/40 backdrop-blur-xl shadow-[0_0_40px_rgba(6,182,212,0.25)] text-white">
          <div className="relative flex items-center justify-center w-8 h-8">
            <span className={`absolute inset-0 rounded-full bg-cyan-500/30 ${dictationState === 'recording' ? 'animate-ping' : ''}`} />
            <div className="relative z-10 w-6 h-6 rounded-full bg-cyan-500 flex items-center justify-center text-xs font-bold text-slate-950">
              🎙️
            </div>
          </div>

          <div className="flex flex-col">
            <div className="flex items-center gap-2">
              <span className="text-xs font-mono font-bold tracking-widest text-cyan-400 uppercase">
                {dictationState === 'recording' ? 'DICTATING' : transcribedText ? 'TYPED' : 'NOTHING HEARD'}
              </span>
            </div>
            <p className="text-xs text-slate-300 max-w-sm truncate mt-0.5 font-sans">
              {dictationState === 'recording' ? 'Speak now. Release F9 or press Ctrl+Alt+D to finish.' : transcribedText || 'Try again, a little closer to the microphone.'}
            </p>
          </div>
        </div>
      </motion.div>
    </AnimatePresence>
  )
}
