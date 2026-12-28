import React, { useState } from 'react'
import { MemoryGraphView } from './MemoryGraphView'
import type {
  AstryxSettings,
  AuditEntry,
  GraphData,
  MemoryItem,
  MemoryStats,
  ProcessItem,
  ReminderItem,
  SentinelAlert,
  TaskItem,
  TelemetryData,
  VoiceProfile,
  WindowItem
} from '../types'

interface RightDrawerProps {
  activeTab: 'brain' | 'core' | 'ops' | 'config'
  onTabChange: (tab: 'brain' | 'core' | 'ops' | 'config') => void
  onClose: () => void
  // Brain
  memories: MemoryItem[]
  memoryStats: MemoryStats | null
  graph: GraphData | null
  memSearch: string
  onMemSearchChange: (v: string) => void
  memCategory: string
  onMemCategoryChange: (v: string) => void
  onAddMemory: (text: string, category: string, importance: number, pinned: boolean) => void
  onTogglePinMemory: (m: MemoryItem) => void
  onDeleteMemory: (id: string) => void
  onDeleteEntity: (id: string) => void
  onScanKB: () => void
  onExportMemories: () => void
  // Core
  telemetry: TelemetryData | null
  cpuHistory: number[]
  ramHistory: number[]
  processes: ProcessItem[]
  windows: WindowItem[]
  alerts: SentinelAlert[]
  auditLogs: AuditEntry[]
  onKillProcess: (pid: number) => void
  onRefreshCore: () => void
  // Ops
  tasks: TaskItem[]
  reminders: ReminderItem[]
  onAddTask: (title: string, priority: string) => void
  onToggleTask: (t: TaskItem) => void
  onDeleteTask: (id: string) => void
  onAddReminder: (message: string, when: string, repeat: string) => void
  onDeleteReminder: (id: string) => void
  // Config
  settings: AstryxSettings
  voiceProfiles: Record<string, VoiceProfile>
  onUpdateSettings: (patch: Partial<AstryxSettings>) => void
  onTestVoice: () => void
}

function RadialGauge({ label, value, sub, color }: { label: string; value: number; sub: string; color: string }): React.ReactElement {
  const clamped = Math.max(0, Math.min(100, value || 0))
  const r = 28
  const circ = 2 * Math.PI * r
  const offset = circ - (clamped / 100) * circ
  return (
    <div className="gauge-card">
      <svg viewBox="0 0 72 72" className="gauge-svg">
        <circle cx="36" cy="36" r={r} fill="none" stroke="rgba(255,255,255,0.08)" strokeWidth="6" />
        <circle
          cx="36"
          cy="36"
          r={r}
          fill="none"
          stroke={color}
          strokeWidth="6"
          strokeLinecap="round"
          strokeDasharray={circ}
          strokeDashoffset={offset}
          transform="rotate(-90 36 36)"
          style={{ transition: 'stroke-dashoffset 0.5s ease' }}
        />
        <text x="36" y="40" textAnchor="middle" fill="#fff" fontSize="13" fontWeight="700">
          {Math.round(clamped)}%
        </text>
      </svg>
      <div className="gauge-label">{label}</div>
      <div className="gauge-sub">{sub}</div>
    </div>
  )
}

function Sparkline({ data, color, label }: { data: number[]; color: string; label: string }): React.ReactElement {
  const w = 290
  const h = 42
  const pts =
    data.length > 1
      ? data.map((v, i) => `${(i / (data.length - 1)) * w},${h - (Math.min(100, Math.max(0, v)) / 100) * (h - 6) - 3}`).join(' ')
      : `0,${h - 4} ${w},${h - 4}`
  return (
    <div className="spark-card">
      <div className="spark-head">
        <span>{label}</span>
        <span style={{ color }}>{data.length ? `${Math.round(data[data.length - 1])}%` : '—'}</span>
      </div>
      <svg viewBox={`0 0 ${w} ${h}`} className="spark-svg">
        <polyline fill="none" stroke={color} strokeWidth="2" points={pts} />
      </svg>
    </div>
  )
}

const CATEGORIES = ['', 'identity', 'preference', 'fact', 'project', 'person', 'instruction', 'code', 'knowledge', 'note']
const THEMES = [
  { id: 'omega-cyan', label: 'Omega Cyan', swatch: '#00f2fe' },
  { id: 'stark-gold', label: 'Stark Gold', swatch: '#fbbf24' },
  { id: 'crimson-friday', label: 'Crimson Friday', swatch: '#f43f5e' },
  { id: 'matrix-emerald', label: 'Matrix Emerald', swatch: '#10b981' }
]

export function RightDrawer(props: RightDrawerProps): React.ReactElement {
  const { activeTab, onTabChange, onClose } = props
  const [newMemText, setNewMemText] = useState('')
  const [newMemCat, setNewMemCat] = useState('fact')
  const [newMemImp, setNewMemImp] = useState(8)
  const [newMemPin, setNewMemPin] = useState(false)

  const [newTaskTitle, setNewTaskTitle] = useState('')
  const [newTaskPrio, setNewTaskPrio] = useState('high')
  const [newRemMsg, setNewRemMsg] = useState('')
  const [newRemWhen, setNewRemWhen] = useState('in 15 minutes')
  const [newRemRepeat, setNewRemRepeat] = useState('none')

  const [showGraph, setShowGraph] = useState(true)

  const disk0 = props.telemetry?.disks?.[0]

  return (
    <aside className="right-drawer no-drag">
      <div className="drawer-tabs">
        <button type="button" className={activeTab === 'brain' ? 'active' : ''} onClick={() => onTabChange('brain')}>
          BRAIN
        </button>
        <button type="button" className={activeTab === 'core' ? 'active' : ''} onClick={() => onTabChange('core')}>
          CORE
        </button>
        <button type="button" className={activeTab === 'ops' ? 'active' : ''} onClick={() => onTabChange('ops')}>
          OPS
        </button>
        <button type="button" className={activeTab === 'config' ? 'active' : ''} onClick={() => onTabChange('config')}>
          CONFIG
        </button>
        <button type="button" className="drawer-close" onClick={onClose} title="Close drawer">
          ✕
        </button>
      </div>

      <div className="drawer-body">
        {activeTab === 'brain' && (
          <div className="drawer-section">
            <div className="stat-grid">
              <div className="mini-stat">
                <strong>{props.memoryStats?.total_memories ?? 0}</strong>
                <span>Memories</span>
              </div>
              <div className="mini-stat">
                <strong>{props.memoryStats?.pinned_memories ?? 0}</strong>
                <span>Pinned</span>
              </div>
              <div className="mini-stat">
                <strong>{props.memoryStats?.graph_entities ?? 0}</strong>
                <span>Entities</span>
              </div>
              <div className="mini-stat">
                <strong>{props.memoryStats?.graph_relations ?? 0}</strong>
                <span>Links</span>
              </div>
            </div>

            <div className="row-actions">
              <button type="button" className="mini-btn" onClick={() => setShowGraph((v) => !v)}>
                {showGraph ? 'Hide Graph' : 'Show Graph'}
              </button>
              <button type="button" className="mini-btn" onClick={props.onScanKB}>
                Scan KB
              </button>
              <button type="button" className="mini-btn" onClick={props.onExportMemories}>
                Export JSON
              </button>
              <button type="button" className="mini-btn" onClick={() => window.api?.openKnowledgeBase?.()}>
                Open Folder
              </button>
            </div>

            {showGraph && <MemoryGraphView graph={props.graph} onDeleteEntity={props.onDeleteEntity} />}

            <div className="panel-card">
              <div className="card-title">Store Permanent Memory</div>
              <textarea
                className="field-input"
                rows={2}
                placeholder="e.g. My preferred stack is TypeScript, React, and FastAPI..."
                value={newMemText}
                onChange={(e) => setNewMemText(e.target.value)}
              />
              <div className="field-row">
                <select className="field-select" value={newMemCat} onChange={(e) => setNewMemCat(e.target.value)}>
                  {CATEGORIES.filter(Boolean).map((c) => (
                    <option key={c} value={c}>
                      {c}
                    </option>
                  ))}
                </select>
                <label className="inline-check" title="Always inject into every prompt">
                  <input type="checkbox" checked={newMemPin} onChange={(e) => setNewMemPin(e.target.checked)} /> Pin
                </label>
                <span className="imp-badge">Imp {newMemImp}</span>
              </div>
              <input
                type="range"
                min={1}
                max={10}
                value={newMemImp}
                onChange={(e) => setNewMemImp(Number(e.target.value))}
                className="field-range"
              />
              <button
                type="button"
                className="primary-btn full"
                onClick={() => {
                  if (!newMemText.trim()) return
                  props.onAddMemory(newMemText.trim(), newMemCat, newMemImp, newMemPin)
                  setNewMemText('')
                }}
              >
                + COMMIT TO SECOND BRAIN
              </button>
            </div>

            <div className="field-row">
              <input
                className="field-input"
                placeholder="Search memories..."
                value={props.memSearch}
                onChange={(e) => props.onMemSearchChange(e.target.value)}
              />
              <select
                className="field-select narrow"
                value={props.memCategory}
                onChange={(e) => props.onMemCategoryChange(e.target.value)}
              >
                {CATEGORIES.map((c) => (
                  <option key={c || 'all'} value={c}>
                    {c || 'all'}
                  </option>
                ))}
              </select>
            </div>

            <div className="item-list">
              {props.memories.length === 0 && <div className="empty-state">No memories match your filter.</div>}
              {props.memories.map((m) => (
                <div key={m.id} className={`mem-card ${m.pinned ? 'pinned' : ''}`}>
                  <div className="mem-head">
                    <span className="cat-pill">{m.category.toUpperCase()}</span>
                    <span className="mem-meta">
                      imp:{m.importance} • {m.source.replace('file:', '')}
                    </span>
                    <div className="mem-actions">
                      <button type="button" onClick={() => props.onTogglePinMemory(m)} title={m.pinned ? 'Unpin' : 'Pin'}>
                        {m.pinned ? '★' : '☆'}
                      </button>
                      <button type="button" onClick={() => props.onDeleteMemory(m.id)} title="Delete">
                        ✕
                      </button>
                    </div>
                  </div>
                  <div className="mem-text">{m.content}</div>
                </div>
              ))}
            </div>
          </div>
        )}

        {activeTab === 'core' && (
          <div className="drawer-section">
            <div className="row-actions spread">
              <span className="card-title" style={{ margin: 0 }}>
                {props.telemetry ? `${props.telemetry.hostname} • ${props.telemetry.ip}` : 'Telemetry Syncing...'}
              </span>
              <button type="button" className="mini-btn" onClick={props.onRefreshCore}>
                Refresh
              </button>
            </div>

            <div className="gauge-grid">
              <RadialGauge
                label="CPU"
                value={props.telemetry?.cpu_percent ?? 0}
                sub={`${props.telemetry?.cpu_cores ?? '-'} cores`}
                color="var(--accent)"
              />
              <RadialGauge
                label="RAM"
                value={props.telemetry?.ram_percent ?? 0}
                sub={props.telemetry ? `${props.telemetry.ram_used_gb}/${props.telemetry.ram_total_gb}G` : '-'}
                color="#a78bfa"
              />
              <RadialGauge
                label="DISK"
                value={disk0?.percent ?? 0}
                sub={disk0 ? `${disk0.used_gb}/${disk0.total_gb}G` : '-'}
                color="#34d399"
              />
              <RadialGauge
                label="BATT"
                value={props.telemetry?.battery?.percent ?? 100}
                sub={props.telemetry?.battery ? (props.telemetry.battery.plugged ? 'AC' : 'BAT') : 'AC'}
                color="#fbbf24"
              />
            </div>

            <Sparkline data={props.cpuHistory} color="var(--accent)" label="CPU Load Timeline" />
            <Sparkline data={props.ramHistory} color="#a78bfa" label="RAM Load Timeline" />

            <div className="panel-card">
              <div className="card-title">Top Processes ({props.telemetry?.process_count ?? 0})</div>
              <div className="compact-list">
                {props.processes.slice(0, 10).map((p) => (
                  <div key={p.pid} className="proc-row">
                    <span className="proc-name" title={p.name}>
                      {p.name}
                    </span>
                    <span className="proc-stat">{p.ram_mb} MB</span>
                    <button type="button" className="kill-btn" onClick={() => props.onKillProcess(p.pid)} title={`Kill PID ${p.pid}`}>
                      KILL
                    </button>
                  </div>
                ))}
              </div>
            </div>

            <div className="panel-card">
              <div className="card-title">Active Windows ({props.windows.length})</div>
              <div className="compact-list">
                {props.windows.slice(0, 8).map((w) => (
                  <div key={w.hwnd} className="win-row" title={w.title}>
                    {w.title}
                  </div>
                ))}
                {props.windows.length === 0 && <div className="empty-state">No active windows reported.</div>}
              </div>
            </div>

            {props.alerts.length > 0 && (
              <div className="panel-card">
                <div className="card-title">Sentinel Alerts</div>
                <div className="compact-list">
                  {props.alerts.slice(0, 6).map((a) => (
                    <div key={a.id} className={`alert-row level-${a.level}`}>
                      <strong>{a.title}:</strong> {a.message}
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div className="panel-card">
              <div className="card-title">Recent Audit Log</div>
              <div className="compact-list">
                {props.auditLogs.slice(0, 10).map((l, idx) => (
                  <div key={idx} className="audit-row">
                    <span className="audit-tool">{l.action}</span>
                    <span className="audit-ms">{l.duration_ms ?? 0}ms</span>
                    <span className="audit-time">{l.timestamp.slice(11, 19)}</span>
                  </div>
                ))}
                {props.auditLogs.length === 0 && <div className="empty-state">No tool executions logged yet.</div>}
              </div>
            </div>
          </div>
        )}

        {activeTab === 'ops' && (
          <div className="drawer-section">
            <div className="panel-card">
              <div className="card-title">Add Task</div>
              <input
                className="field-input"
                placeholder="Mission or task title..."
                value={newTaskTitle}
                onChange={(e) => setNewTaskTitle(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && newTaskTitle.trim()) {
                    props.onAddTask(newTaskTitle.trim(), newTaskPrio)
                    setNewTaskTitle('')
                  }
                }}
              />
              <div className="field-row">
                <select className="field-select" value={newTaskPrio} onChange={(e) => setNewTaskPrio(e.target.value)}>
                  <option value="low">Low</option>
                  <option value="medium">Medium</option>
                  <option value="high">High</option>
                  <option value="critical">Critical</option>
                </select>
                <button
                  type="button"
                  className="primary-btn"
                  onClick={() => {
                    if (!newTaskTitle.trim()) return
                    props.onAddTask(newTaskTitle.trim(), newTaskPrio)
                    setNewTaskTitle('')
                  }}
                >
                  + ADD
                </button>
              </div>
            </div>

            <div className="item-list">
              {props.tasks.map((t) => (
                <div key={t.id} className={`task-row ${t.status === 'done' ? 'done' : ''}`}>
                  <input type="checkbox" checked={t.status === 'done'} onChange={() => props.onToggleTask(t)} />
                  <div className="task-info">
                    <span className="task-title">{t.title}</span>
                    <span className={`prio-pill prio-${t.priority}`}>{t.priority}</span>
                  </div>
                  <button type="button" className="icon-del" onClick={() => props.onDeleteTask(t.id)}>
                    ✕
                  </button>
                </div>
              ))}
              {props.tasks.length === 0 && <div className="empty-state">No open tasks.</div>}
            </div>

            <div className="panel-card" style={{ marginTop: 10 }}>
              <div className="card-title">Schedule Reminder</div>
              <input
                className="field-input"
                placeholder="Reminder message..."
                value={newRemMsg}
                onChange={(e) => setNewRemMsg(e.target.value)}
              />
              <div className="field-row">
                <input
                  className="field-input"
                  placeholder="in 15 minutes / 18:30"
                  value={newRemWhen}
                  onChange={(e) => setNewRemWhen(e.target.value)}
                />
                <select className="field-select narrow" value={newRemRepeat} onChange={(e) => setNewRemRepeat(e.target.value)}>
                  <option value="none">Once</option>
                  <option value="hourly">Hourly</option>
                  <option value="daily">Daily</option>
                  <option value="weekly">Weekly</option>
                </select>
              </div>
              <button
                type="button"
                className="primary-btn full"
                onClick={() => {
                  if (!newRemMsg.trim() || !newRemWhen.trim()) return
                  props.onAddReminder(newRemMsg.trim(), newRemWhen.trim(), newRemRepeat)
                  setNewRemMsg('')
                }}
              >
                + SET REMINDER
              </button>
            </div>

            <div className="item-list">
              {props.reminders.map((r) => (
                <div key={r.id} className="rem-row">
                  <div>
                    <div className="rem-msg">{r.message}</div>
                    <div className="rem-time">
                      {r.trigger_at.replace('T', ' ')} {r.repeat !== 'none' ? `• ${r.repeat}` : ''}
                    </div>
                  </div>
                  <button type="button" className="icon-del" onClick={() => props.onDeleteReminder(r.id)}>
                    ✕
                  </button>
                </div>
              ))}
              {props.reminders.length === 0 && <div className="empty-state">No active reminders.</div>}
            </div>
          </div>
        )}

        {activeTab === 'config' && (
          <div className="drawer-section">
            <div className="panel-card">
              <div className="card-title">HUD Theme</div>
              <div className="theme-grid">
                {THEMES.map((th) => (
                  <button
                    key={th.id}
                    type="button"
                    className={`theme-chip ${props.settings.theme === th.id ? 'active' : ''}`}
                    onClick={() => props.onUpdateSettings({ theme: th.id })}
                  >
                    <span className="swatch" style={{ background: th.swatch }} />
                    {th.label}
                  </button>
                ))}
              </div>
            </div>

            <div className="panel-card">
              <div className="card-title">Identity & Permanent Rules</div>
              <input
                className="field-input"
                placeholder="Your name (e.g. Allen)"
                value={props.settings.user_name}
                onChange={(e) => props.onUpdateSettings({ user_name: e.target.value })}
              />
              <textarea
                className="field-input"
                rows={3}
                placeholder="Permanent instructions always injected into Astryx..."
                value={props.settings.custom_instructions}
                onChange={(e) => props.onUpdateSettings({ custom_instructions: e.target.value })}
              />
            </div>

            <div className="panel-card">
              <div className="card-title">Neural Voice & STT</div>
              <select
                className="field-select full"
                value={props.settings.voice_profile}
                onChange={(e) => props.onUpdateSettings({ voice_profile: e.target.value })}
              >
                {Object.entries(props.voiceProfiles).map(([key, vp]) => (
                  <option key={key} value={key}>
                    {vp.label}
                  </option>
                ))}
              </select>
              <label className="slider-label">
                Rate: {props.settings.voice_rate >= 0 ? `+${props.settings.voice_rate}` : props.settings.voice_rate}%
                <input
                  type="range"
                  min={-40}
                  max={40}
                  value={props.settings.voice_rate}
                  onChange={(e) => props.onUpdateSettings({ voice_rate: Number(e.target.value) })}
                  className="field-range"
                />
              </label>
              <label className="slider-label">
                Pitch: {props.settings.voice_pitch >= 0 ? `+${props.settings.voice_pitch}` : props.settings.voice_pitch}Hz
                <input
                  type="range"
                  min={-15}
                  max={15}
                  value={props.settings.voice_pitch}
                  onChange={(e) => props.onUpdateSettings({ voice_pitch: Number(e.target.value) })}
                  className="field-range"
                />
              </label>
              <div className="field-row">
                <select
                  className="field-select"
                  value={props.settings.whisper_engine}
                  onChange={(e) => props.onUpdateSettings({ whisper_engine: e.target.value })}
                >
                  <option value="auto">STT: Auto (Groq Turbo → Local)</option>
                  <option value="groq">STT: Groq Whisper Large v3</option>
                  <option value="local">STT: Local Faster-Whisper</option>
                </select>
                <button type="button" className="mini-btn" onClick={props.onTestVoice}>
                  Test Voice
                </button>
              </div>
            </div>

            <div className="panel-card">
              <div className="card-title">Cognitive Controls</div>
              <label className="slider-label">
                Reasoning Effort: <strong>{props.settings.reasoning_effort}</strong>
                <select
                  className="field-select full"
                  value={props.settings.reasoning_effort}
                  onChange={(e) => props.onUpdateSettings({ reasoning_effort: e.target.value })}
                >
                  <option value="low">Low (Ultra Fast)</option>
                  <option value="medium">Medium (Balanced)</option>
                  <option value="high">High (Deep Thinking)</option>
                </select>
              </label>
              <label className="slider-label">
                Max Autonomous Steps: <strong>{props.settings.max_tool_steps}</strong>
                <input
                  type="range"
                  min={4}
                  max={25}
                  value={props.settings.max_tool_steps}
                  onChange={(e) => props.onUpdateSettings({ max_tool_steps: Number(e.target.value) })}
                  className="field-range"
                />
              </label>
              {(
                [
                  ['tts_enabled', 'Speak Responses (Neural TTS)'],
                  ['auto_memory', 'Auto-Learn Memories & Graph'],
                  ['auto_compaction', 'Auto-Compact Long Threads'],
                  ['proactive_sentinel', 'Proactive Sentinel Health Alerts'],
                  ['safe_delete', 'Safe Delete (Recycle Bin)'],
                  ['local_only', 'Local-Only Sovereign Mode'],
                  ['clap_trigger', 'Clap-to-Talk Audio Trigger']
                ] as const
              ).map(([key, label]) => (
                <label key={key} className="toggle-row">
                  <span>{label}</span>
                  <input
                    type="checkbox"
                    checked={Boolean(props.settings[key])}
                    onChange={(e) => props.onUpdateSettings({ [key]: e.target.checked })}
                  />
                </label>
              ))}
            </div>
          </div>
        )}
      </div>
    </aside>
  )
}
