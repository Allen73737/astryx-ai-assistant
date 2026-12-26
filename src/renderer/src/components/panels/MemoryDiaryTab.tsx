import React, { useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'

interface DiaryEntry {
  date: string
  summary: string
  tags: string
  timestamp: number
}

export const MemoryDiaryTab: React.FC = () => {
  const ws = useJarvisStore((s) => s.ws)
  const [entries, setEntries] = useState<DiaryEntry[]>([])
  const [loading, setLoading] = useState(false)

  const fetchEntries = () => {
    if (!ws || ws.readyState !== WebSocket.OPEN) return
    setLoading(true)
    ws.send(JSON.stringify({
      type: 'chat',
      payload: { message: '<GETDIARY>fetch</GETDIARY>' }
    }))
  }

  useEffect(() => {
    if (!ws) return
    const handleMsg = (e: MessageEvent) => {
      try {
        const data = JSON.parse(e.data)
        if (data.type === 'tool_result' && data.payload?.tool === 'GETDIARY') {
          const parsed = JSON.parse(data.payload.result || '[]')
          setEntries(parsed)
          setLoading(false)
        }
      } catch {}
    }
    ws.addEventListener('message', handleMsg)
    fetchEntries()
    return () => ws.removeEventListener('message', handleMsg)
  }, [ws])

  return (
    <div className="flex flex-col h-full bg-slate-950/40 p-4 text-white overflow-y-auto font-sans">
      <div className="flex items-center justify-between mb-4 border-b border-cyan-500/20 pb-3">
        <div>
          <h2 className="text-sm font-mono font-bold tracking-wider text-cyan-400 uppercase">
            📖 MEMORY & DIARY VIEWER
          </h2>
          <p className="text-[10px] text-slate-400 font-mono mt-0.5">
            Automated Daily Context & Redacted Personal Log
          </p>
        </div>
        <button
          onClick={fetchEntries}
          className="px-3 py-1 text-xs font-mono bg-cyan-500/10 hover:bg-cyan-500/20 border border-cyan-500/30 rounded text-cyan-300 transition-all cursor-pointer"
        >
          {loading ? 'Refreshing...' : '🔄 Sync Log'}
        </button>
      </div>

      <div className="space-y-3">
        {entries.length === 0 ? (
          <div className="text-center py-10 text-slate-500 text-xs font-mono border border-dashed border-slate-800 rounded-lg">
            No diary entries recorded yet. Astryx generates logs automatically as you converse.
          </div>
        ) : (
          entries.map((entry, idx) => (
            <motion.div
              key={idx}
              initial={{ opacity: 0, y: 5 }}
              animate={{ opacity: 1, y: 0 }}
              className="p-3 rounded-lg bg-slate-900/60 border border-slate-800 hover:border-cyan-500/30 transition-all"
            >
              <div className="flex items-center justify-between mb-2">
                <span className="text-xs font-mono font-bold text-cyan-300">
                  📅 {entry.date}
                </span>
                <span className="px-1.5 py-0.5 text-[9px] font-mono bg-emerald-500/10 text-emerald-400 border border-emerald-500/20 rounded">
                  🔒 PII SANITIZED
                </span>
              </div>
              <p className="text-xs text-slate-300 leading-relaxed whitespace-pre-wrap font-sans">
                {entry.summary}
              </p>
            </motion.div>
          ))
        )}
      </div>
    </div>
  )
}
