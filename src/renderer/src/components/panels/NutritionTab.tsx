import React, { useState } from 'react'
import { motion } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'

export const NutritionTab: React.FC = () => {
  const ws = useJarvisStore((s) => s.ws)
  const [mealInput, setMealInput] = useState('')
  const [logStatus, setLogStatus] = useState<string | null>(null)

  const handleLogMeal = (e: React.FormEvent) => {
    e.preventDefault()
    if (!mealInput.trim() || !ws) return

    ws.send(JSON.stringify({
      type: 'chat',
      payload: { message: `<LOGMEAL>${mealInput}</LOGMEAL>` }
    }))

    setLogStatus(`Logged: "${mealInput}"`)
    setMealInput('')
    setTimeout(() => setLogStatus(null), 3000)
  }

  return (
    <div className="flex flex-col h-full bg-slate-950/40 p-4 text-white font-sans overflow-y-auto">
      <div className="border-b border-emerald-500/20 pb-3 mb-4">
        <h2 className="text-sm font-mono font-bold tracking-wider text-emerald-400 uppercase">
          🥗 NUTRITION & HEALTH TRACKER
        </h2>
        <p className="text-[10px] text-slate-400 font-mono mt-0.5">
          Local Calorie Budget & Macro Analytics
        </p>
      </div>

      {/* Quick Meal Log Form */}
      <form onSubmit={handleLogMeal} className="mb-6 space-y-2">
        <label className="text-xs font-mono text-slate-300">Quick Meal Log</label>
        <div className="flex gap-2">
          <input
            type="text"
            value={mealInput}
            onChange={(e) => setMealInput(e.target.value)}
            placeholder="e.g. Grilled chicken breast with brown rice..."
            className="flex-1 px-3 py-2 text-xs bg-slate-900 border border-slate-800 rounded focus:border-emerald-500 outline-none text-white font-sans"
          />
          <button
            type="submit"
            className="px-4 py-2 text-xs font-mono font-bold bg-emerald-500/20 hover:bg-emerald-500/30 text-emerald-300 border border-emerald-500/40 rounded transition-all cursor-pointer"
          >
            LOG MEAL
          </button>
        </div>
        {logStatus && (
          <motion.div initial={{ opacity: 0 }} animate={{ opacity: 1 }} className="text-xs font-mono text-emerald-400 mt-1">
            ✓ {logStatus}
          </motion.div>
        )}
      </form>

      {/* Daily Progress Visualizer */}
      <div className="p-4 rounded-xl bg-slate-900/60 border border-slate-800 space-y-4">
        <div className="flex items-center justify-between">
          <span className="text-xs font-mono font-bold text-slate-300">Daily Calorie Target</span>
          <span className="text-xs font-mono text-emerald-400">1,250 / 2,000 kcal</span>
        </div>

        <div className="h-2 w-full bg-slate-800 rounded-full overflow-hidden">
          <div className="h-full bg-emerald-400 rounded-full transition-all" style={{ width: '62.5%' }} />
        </div>

        <div className="grid grid-cols-3 gap-2 pt-2 border-t border-slate-800 text-center">
          <div className="p-2 rounded bg-slate-950/60 border border-slate-800">
            <span className="block text-[10px] font-mono text-slate-400 uppercase">Protein</span>
            <span className="text-xs font-mono font-bold text-cyan-400">85g</span>
          </div>
          <div className="p-2 rounded bg-slate-950/60 border border-slate-800">
            <span className="block text-[10px] font-mono text-slate-400 uppercase">Carbs</span>
            <span className="text-xs font-mono font-bold text-amber-400">140g</span>
          </div>
          <div className="p-2 rounded bg-slate-950/60 border border-slate-800">
            <span className="block text-[10px] font-mono text-slate-400 uppercase">Fats</span>
            <span className="text-xs font-mono font-bold text-rose-400">42g</span>
          </div>
        </div>
      </div>
    </div>
  )
}
