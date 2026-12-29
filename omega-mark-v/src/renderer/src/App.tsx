import React, { useCallback, useEffect, useRef, useState } from 'react'
import { MarkdownView } from './components/MarkdownView'
import { ReactorOrb } from './components/ReactorOrb'
import { RightDrawer } from './components/RightDrawer'
import type {
  AstryxSettings,
  AttachmentMeta,
  AuditEntry,
  ChatMessage,
  Conversation,
  GraphData,
  MemoryItem,
  MemoryStats,
  ProcessItem,
  ReminderItem,
  SentinelAlert,
  TaskItem,
  TelemetryData,
  ToolEvent,
  VoiceProfile,
  WindowItem
} from './types'

const API_BASE = 'http://127.0.0.1:8002'
const WS_URL = 'ws://127.0.0.1:8002/ws'

const DEFAULT_SETTINGS: AstryxSettings = {
  mode: 'omega',
  local_only: false,
  tts_enabled: true,
  voice_profile: 'ryan',
  voice_rate: 4,
  voice_pitch: 0,
  whisper_engine: 'auto',
  auto_memory: true,
  auto_compaction: true,
  proactive_sentinel: true,
  max_tool_steps: 16,
  reasoning_effort: 'medium',
  user_name: '',
  custom_instructions: '',
  safe_delete: true,
  clap_trigger: false,
  theme: 'omega-cyan'
}

const MODES = [
  { id: 'omega', label: 'OMEGA', tip: 'Deep gpt-oss-120b reasoning + 16 autonomous steps' },
  { id: 'auto', label: 'AUTO', tip: 'Smart adaptive routing' },
  { id: 'turbo', label: 'TURBO', tip: 'Ultra-fast Qwen 3.8 27B' },
  { id: 'vision', label: 'VISION', tip: 'Multimodal screen & image analysis' },
  { id: 'swarm', label: 'SWARM', tip: '3 parallel specialist agents + synthesis' },
  { id: 'local', label: 'LOCAL', tip: '100% offline LM Studio / Ollama' }
]

const SLASH_COMMANDS = [
  { cmd: '/omega ', desc: 'Deep 120B autonomous reasoning' },
  { cmd: '/swarm ', desc: 'Deploy 3-agent parallel specialist swarm' },
  { cmd: '/turbo ', desc: 'Ultra-fast Qwen 3.8 reply' },
  { cmd: '/local ', desc: 'Force offline local model' },
  { cmd: '/screen ', desc: 'Capture & inspect your live monitor' },
  { cmd: '/research ', desc: 'Multi-source deep web dossier' },
  { cmd: 'Remember permanently: ', desc: 'Store a pinned Second Brain fact' },
  { cmd: 'What do you remember about me?', desc: 'Audit Astryx memory recall' },
  { cmd: 'Remind me in 15 minutes to ', desc: 'Schedule proactive voice reminder' }
]

export default function App(): React.ReactElement {
  // Core connection & status
  const [status, setStatus] = useState<string>('connecting')
  const [statusDetail, setStatusDetail] = useState<string>('SYNCING NEURAL CORE...')
  const [toolsCount, setToolsCount] = useState<number>(56)
  const [primaryModel, setPrimaryModel] = useState<string>('openai/gpt-oss-120b')
  const [isPinnedOnTop, setIsPinnedOnTop] = useState<boolean>(false)
  const [isSpeaking, setIsSpeaking] = useState<boolean>(false)

  // Layout panels
  const [leftOpen, setLeftOpen] = useState<boolean>(true)
  const [rightOpen, setRightOpen] = useState<boolean>(true)
  const [drawerTab, setDrawerTab] = useState<'brain' | 'core' | 'ops' | 'config'>('brain')

  // Conversations & messages
  const [conversations, setConversations] = useState<Conversation[]>([])
  const [convSearch, setConvSearch] = useState<string>('')
  const [activeConvId, setActiveConvId] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [streamText, setStreamText] = useState<string>('')
  const [liveTools, setLiveTools] = useState<ToolEvent[]>([])
  const [liveReasoning, setLiveReasoning] = useState<string[]>([])
  const [expandedTools, setExpandedTools] = useState<Record<string, boolean>>({})

  // Composer & attachments
  const [input, setInput] = useState<string>('')
  const [attachments, setAttachments] = useState<AttachmentMeta[]>([])
  const [indexUploads, setIndexUploads] = useState<boolean>(false)
  const [isDragging, setIsDragging] = useState<boolean>(false)

  // Voice capture
  const [isRecording, setIsRecording] = useState<boolean>(false)
  const [audioLevel, setAudioLevel] = useState<number>(0)

  // Drawer data
  const [memories, setMemories] = useState<MemoryItem[]>([])
  const [memoryStats, setMemoryStats] = useState<MemoryStats | null>(null)
  const [memSearch, setMemSearch] = useState<string>('')
  const [memCategory, setMemCategory] = useState<string>('')
  const [graph, setGraph] = useState<GraphData | null>(null)

  const [telemetry, setTelemetry] = useState<TelemetryData | null>(null)
  const [cpuHistory, setCpuHistory] = useState<number[]>([])
  const [ramHistory, setRamHistory] = useState<number[]>([])
  const [processes, setProcesses] = useState<ProcessItem[]>([])
  const [windows, setWindows] = useState<WindowItem[]>([])
  const [alerts, setAlerts] = useState<SentinelAlert[]>([])
  const [toasts, setToasts] = useState<SentinelAlert[]>([])
  const [auditLogs, setAuditLogs] = useState<AuditEntry[]>([])

  const [tasks, setTasks] = useState<TaskItem[]>([])
  const [reminders, setReminders] = useState<ReminderItem[]>([])
  const [settings, setSettings] = useState<AstryxSettings>(DEFAULT_SETTINGS)
  const [voiceProfiles, setVoiceProfiles] = useState<Record<string, VoiceProfile>>({})

  // Refs (avoid stale closures inside WS / RAF / hotkey listeners!)
  const wsRef = useRef<WebSocket | null>(null)
  const activeConvRef = useRef<string | null>(null)
  const settingsRef = useRef<AstryxSettings>(DEFAULT_SETTINGS)
  const isRecordingRef = useRef<boolean>(false)
  const mediaRecorderRef = useRef<MediaRecorder | null>(null)
  const audioCtxRef = useRef<AudioContext | null>(null)
  const streamChunksRef = useRef<BlobPart[]>([])
  const recordTimerRef = useRef<number | null>(null)
  const streamAccRef = useRef<string>('')
  const liveToolsRef = useRef<ToolEvent[]>([])
  const liveReasoningRef = useRef<string[]>([])
  const lastMemSavedRef = useRef<string[]>([])
  const messagesEndRef = useRef<HTMLDivElement | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  useEffect(() => {
    activeConvRef.current = activeConvId
  }, [activeConvId])

  useEffect(() => {
    settingsRef.current = settings
    document.documentElement.setAttribute('data-theme', settings.theme || 'omega-cyan')
  }, [settings])

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
  }, [messages, streamText, liveTools, liveReasoning])

  // ── API Fetch Helpers ──
  const fetchJSON = useCallback(async (path: string, init?: RequestInit) => {
    const res = await fetch(`${API_BASE}${path}`, init)
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    return res.json()
  }, [])

  const loadConversations = useCallback(
    async (search = '') => {
      try {
        const data = await fetchJSON(`/conversations?search=${encodeURIComponent(search)}`)
        setConversations(data.conversations || [])
      } catch {
        // ignore offline
      }
    },
    [fetchJSON]
  )

  const openConversation = useCallback(
    async (convId: string) => {
      try {
        const data = await fetchJSON(`/conversations/${convId}`)
        setActiveConvId(convId)
        setMessages(data.messages || [])
        setStreamText('')
        setLiveTools([])
        setLiveReasoning([])
        liveToolsRef.current = []
        liveReasoningRef.current = []
      } catch {
        // ignore
      }
    },
    [fetchJSON]
  )

  const createNewConversation = useCallback(async () => {
    try {
      const data = await fetchJSON('/conversations', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ title: 'New Directive', mode: settingsRef.current.mode })
      })
      const conv: Conversation = data.conversation
      setActiveConvId(conv.id)
      setMessages([])
      setStreamText('')
      setLiveTools([])
      setLiveReasoning([])
      await loadConversations(convSearch)
      return conv.id
    } catch {
      return null
    }
  }, [fetchJSON, loadConversations, convSearch])

  const loadMemories = useCallback(async () => {
    try {
      const qs = new URLSearchParams()
      if (memSearch.trim()) qs.set('query', memSearch.trim())
      if (memCategory) qs.set('category', memCategory)
      const [mData, gData] = await Promise.all([fetchJSON(`/memories?${qs.toString()}`), fetchJSON('/graph')])
      setMemories(mData.memories || [])
      setMemoryStats(mData.stats || null)
      setGraph(gData)
    } catch {
      // ignore
    }
  }, [fetchJSON, memSearch, memCategory])

  const loadCoreData = useCallback(async () => {
    try {
      const [pData, wData, aData, tData] = await Promise.all([
        fetchJSON('/processes?limit=15'),
        fetchJSON('/windows'),
        fetchJSON('/audit?limit=25'),
        fetchJSON('/telemetry')
      ])
      setProcesses(pData.processes || [])
      setWindows(wData.windows || [])
      setAuditLogs(aData.logs || [])
      if (tData.telemetry) setTelemetry(tData.telemetry)
      if (tData.alerts) setAlerts(tData.alerts)
    } catch {
      // ignore
    }
  }, [fetchJSON])

  const loadOpsData = useCallback(async () => {
    try {
      const [tData, rData] = await Promise.all([fetchJSON('/tasks'), fetchJSON('/reminders')])
      setTasks(tData.tasks || [])
      setReminders(rData.reminders || [])
    } catch {
      // ignore
    }
  }, [fetchJSON])

  const loadInitialState = useCallback(async () => {
    try {
      const [sData, cData] = await Promise.all([fetchJSON('/settings'), fetchJSON('/conversations')])
      if (sData.settings) setSettings({ ...DEFAULT_SETTINGS, ...sData.settings })
      if (sData.voice_profiles) setVoiceProfiles(sData.voice_profiles)
      const list: Conversation[] = cData.conversations || []
      setConversations(list)
      if (!activeConvRef.current && list.length > 0) {
        await openConversation(list[0].id)
      }
      await Promise.all([loadMemories(), loadCoreData(), loadOpsData()])
    } catch {
      // retry happens on WS open
    }
  }, [fetchJSON, openConversation, loadMemories, loadCoreData, loadOpsData])

  useEffect(() => {
    loadMemories()
  }, [memSearch, memCategory, loadMemories])

  useEffect(() => {
    const t = setTimeout(() => loadConversations(convSearch), 180)
    return () => clearTimeout(t)
  }, [convSearch, loadConversations])

  // ── Toast Helper ──
  const pushToast = useCallback((alert: SentinelAlert) => {
    setToasts((prev) => [alert, ...prev].slice(0, 4))
    setTimeout(() => {
      setToasts((prev) => prev.filter((x) => x.id !== alert.id))
    }, 7000)
  }, [])

  // ── Voice Capture (Zero Stale Closure!) ──
  const stopRecording = useCallback(() => {
    if (recordTimerRef.current) {
      window.clearTimeout(recordTimerRef.current)
      recordTimerRef.current = null
    }
    if (mediaRecorderRef.current?.state === 'recording') {
      mediaRecorderRef.current.stop()
    }
    isRecordingRef.current = false
    setIsRecording(false)
    setStatus('thinking')
    setStatusDetail('TRANSCRIBING WITH WHISPER...')
  }, [])

  const startRecording = useCallback(() => {
    if (isRecordingRef.current || !mediaRecorderRef.current) return
    // Barge-in: stop Astryx speaking when user starts talking!
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'stop_tts' }))
    }
    streamChunksRef.current = []
    mediaRecorderRef.current.start()
    isRecordingRef.current = true
    setIsRecording(true)
    setStatus('listening')
    setStatusDetail('LISTENING — TAP OR WAIT TO TRANSMIT')
    recordTimerRef.current = window.setTimeout(() => {
      if (isRecordingRef.current) stopRecording()
    }, 12000)
  }, [stopRecording])

  const toggleRecording = useCallback(() => {
    if (isRecordingRef.current) stopRecording()
    else startRecording()
  }, [startRecording, stopRecording])

  const setupAudio = useCallback(async () => {
    if (mediaRecorderRef.current) return
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const mr = new MediaRecorder(stream)
      mediaRecorderRef.current = mr
      mr.ondataavailable = (e) => {
        if (e.data.size > 0) streamChunksRef.current.push(e.data)
      }
      mr.onstop = () => {
        const blob = new Blob(streamChunksRef.current, { type: 'audio/webm' })
        streamChunksRef.current = []
        if (blob.size < 600) {
          setStatus('idle')
          setStatusDetail('READY')
          return
        }
        const reader = new FileReader()
        reader.readAsDataURL(blob)
        reader.onloadend = () => {
          const b64 = reader.result?.toString().split(',')[1]
          if (wsRef.current?.readyState === WebSocket.OPEN && b64) {
            wsRef.current.send(
              JSON.stringify({
                type: 'audio_chunk',
                payload: {
                  audio: b64,
                  conv_id: activeConvRef.current,
                  mode: settingsRef.current.mode
                }
              })
            )
          }
        }
      }

      const ctx = new AudioContext()
      audioCtxRef.current = ctx
      const analyser = ctx.createAnalyser()
      analyser.fftSize = 256
      ctx.createMediaStreamSource(stream).connect(analyser)
      const data = new Uint8Array(analyser.frequencyBinCount)
      let lastClap = 0

      const tick = (): void => {
        analyser.getByteFrequencyData(data)
        let sum = 0
        for (let i = 0; i < data.length; i++) sum += data[i]
        const avg = sum / data.length
        setAudioLevel(isRecordingRef.current ? Math.min(1, avg / 75) : 0)

        if (settingsRef.current.clap_trigger && avg > 105 && !isRecordingRef.current) {
          const now = Date.now()
          if (now - lastClap > 3000) {
            lastClap = now
            startRecording()
          }
        }
        requestAnimationFrame(tick)
      }
      tick()
    } catch {
      // mic optional; text mode still 100% works
    }
  }, [startRecording])

  // ── WebSocket Connection ──
  useEffect(() => {
    let timer: number
    let disposed = false

    const connect = (): void => {
      if (disposed) return
      const socket = new WebSocket(WS_URL)
      wsRef.current = socket

      socket.onopen = () => {
        setStatus('idle')
        setStatusDetail('ASTRYX OMEGA ONLINE')
        loadInitialState()
        setupAudio()
      }

      socket.onmessage = (event) => {
        try {
          const msg = JSON.parse(event.data)
          const { type, payload } = msg

          if (type === 'system_ready') {
            setToolsCount(payload.tools_count || 56)
            if (payload.primary_model) setPrimaryModel(payload.primary_model)
            if (payload.memory_stats) setMemoryStats(payload.memory_stats)
            if (payload.settings) setSettings((prev) => ({ ...prev, ...payload.settings }))
            setStatus('idle')
            setStatusDetail(`ONLINE • ${payload.tools_count || 56} SOVEREIGN TOOLS`)
          } else if (type === 'status') {
            const st = String(payload || 'idle')
            setStatus(st)
            const map: Record<string, string> = {
              idle: 'ASTRYX OMEGA READY',
              thinking: 'DEEP REASONING...',
              tool: 'EXECUTING AUTONOMOUS TOOLS...',
              swarm: 'SWARM SPECIALISTS DEPLOYED...',
              speaking: 'SPEAKING...'
            }
            setStatusDetail(map[st] || st.toUpperCase())
          } else if (type === 'voice_state') {
            setIsSpeaking(Boolean(payload?.speaking))
          } else if (type === 'settings_updated') {
            setSettings((prev) => ({ ...prev, ...payload }))
          } else if (type === 'telemetry') {
            setTelemetry(payload)
            setCpuHistory((prev) => [...prev.slice(-29), payload.cpu_percent ?? 0])
            setRamHistory((prev) => [...prev.slice(-29), payload.ram_percent ?? 0])
          } else if (type === 'transcription') {
            const text = typeof payload === 'string' ? payload : payload?.text
            if (text) {
              setMessages((prev) => [
                ...prev,
                { id: `u-${Date.now()}`, role: 'user', content: text, created_at: new Date().toISOString() }
              ])
            }
          } else if (type === 'reasoning') {
            const txt = payload?.text || ''
            if (txt) {
              liveReasoningRef.current = [...liveReasoningRef.current, `[Step ${payload?.step ?? 1} · ${payload?.model ?? ''}] ${txt}`]
              setLiveReasoning([...liveReasoningRef.current])
            }
          } else if (type === 'tool_call') {
            const ev: ToolEvent = {
              id: payload.id || `tc-${Date.now()}-${Math.random()}`,
              tool: payload.tool,
              args: payload.args,
              step: payload.step,
              status: 'running'
            }
            liveToolsRef.current = [...liveToolsRef.current, ev]
            setLiveTools([...liveToolsRef.current])
            setStatus('tool')
            setStatusDetail(`EXECUTING: ${payload.tool}`)
          } else if (type === 'tool_result') {
            liveToolsRef.current = liveToolsRef.current.map((ev) =>
              (payload.id && ev.id === payload.id) || (!ev.result && ev.tool === payload.tool)
                ? { ...ev, result: payload.result, duration_ms: payload.duration_ms, status: payload.status || 'ok', image: payload.image || null }
                : ev
            )
            setLiveTools([...liveToolsRef.current])
          } else if (type === 'reply_chunk') {
            streamAccRef.current += String(payload || '')
            setStreamText(streamAccRef.current)
          } else if (type === 'reply') {
            const full = typeof payload === 'string' ? payload : payload?.text || streamAccRef.current
            const finalTools = payload?.tool_events?.length ? payload.tool_events : liveToolsRef.current
            const finalReason = payload?.reasoning || liveReasoningRef.current.join('\n\n')
            const memSaved = lastMemSavedRef.current
            setMessages((prev) => [
              ...prev,
              {
                id: String(payload?.id || `a-${Date.now()}`),
                role: 'assistant',
                content: full,
                reasoning: finalReason,
                tool_events: finalTools,
                memories_saved: memSaved,
                model: payload?.model || '',
                latency_ms: payload?.latency_ms || 0,
                created_at: payload?.created_at || new Date().toISOString()
              }
            ])
            streamAccRef.current = ''
            liveToolsRef.current = []
            liveReasoningRef.current = []
            lastMemSavedRef.current = []
            setStreamText('')
            setLiveTools([])
            setLiveReasoning([])
            if (payload?.conversation_id && !activeConvRef.current) {
              setActiveConvId(payload.conversation_id)
            }
            loadCoreData()
            loadOpsData()
          } else if (type === 'memory_saved') {
            const items: string[] = payload?.items || []
            if (items.length) {
              lastMemSavedRef.current = items
              setMessages((prev) => {
                if (!prev.length) return prev
                const copy = [...prev]
                const last = copy[copy.length - 1]
                if (last.role === 'assistant') {
                  copy[copy.length - 1] = { ...last, memories_saved: [...(last.memories_saved || []), ...items] }
                }
                return copy
              })
              loadMemories()
              pushToast({
                id: `mem-${Date.now()}`,
                level: 'info',
                title: `Learned ${items.length} Memor${items.length > 1 ? 'ies' : 'y'}`,
                message: items[0],
                timestamp: new Date().toISOString()
              })
            }
          } else if (type === 'conversation_updated') {
            if (payload?.id) {
              if (!activeConvRef.current) setActiveConvId(payload.id)
              setConversations((prev) => {
                const others = prev.filter((c) => c.id !== payload.id)
                return [payload, ...others]
              })
            }
          } else if (type === 'sentinel_alert' || type === 'reminder_alert') {
            const alert: SentinelAlert =
              type === 'reminder_alert'
                ? { id: `rem-${Date.now()}`, level: 'reminder', title: 'Reminder Due', message: payload.message, timestamp: new Date().toISOString() }
                : payload
            setAlerts((prev) => [alert, ...prev].slice(0, 30))
            pushToast(alert)
            if (type === 'reminder_alert') loadOpsData()
          } else if (type === 'stopped') {
            streamAccRef.current = ''
            setStreamText('')
            setLiveTools([])
            setLiveReasoning([])
            setStatus('idle')
            setStatusDetail('INTERRUPTED')
          } else if (type === 'error') {
            pushToast({ id: `err-${Date.now()}`, level: 'critical', title: 'Core Alert', message: String(payload), timestamp: new Date().toISOString() })
          }
        } catch (e) {
          console.error('WS parse err', e)
        }
      }

      socket.onclose = () => {
        if (!disposed) {
          setStatus('offline')
          setStatusDetail('CORE OFFLINE • RECONNECTING...')
          timer = window.setTimeout(connect, 2500)
        }
      }
      socket.onerror = () => socket.close()
    }

    connect()
    window.api?.isAlwaysOnTop?.().then(setIsPinnedOnTop).catch(() => {})

    return () => {
      disposed = true
      window.clearTimeout(timer)
      wsRef.current?.close()
      audioCtxRef.current?.close().catch(() => {})
    }
  }, [loadInitialState, setupAudio, loadCoreData, loadOpsData, loadMemories, pushToast])

  // ── Global Electron Hotkey Actions ──
  const sendMessage = useCallback(
    async (overrideText?: string, overrideMode?: string) => {
      const text = (overrideText ?? input).trim()
      if (!text && attachments.length === 0) return
      if (!wsRef.current || wsRef.current.readyState !== WebSocket.OPEN) return

      let convId = activeConvRef.current
      if (!convId) {
        convId = await createNewConversation()
      }

      const payloadText = text || 'Analyze the attached file(s).'
      const userMsg: ChatMessage = {
        id: `u-${Date.now()}`,
        role: 'user',
        content: payloadText,
        attachments: [...attachments],
        created_at: new Date().toISOString()
      }
      setMessages((prev) => [...prev, userMsg])
      setInput('')
      setAttachments([])
      liveToolsRef.current = []
      liveReasoningRef.current = []
      streamAccRef.current = ''
      setLiveTools([])
      setLiveReasoning([])
      setStreamText('')
      setStatus('thinking')
      setStatusDetail('ORCHESTRATING DIRECTIVE...')

      wsRef.current.send(
        JSON.stringify({
          type: 'chat',
          payload: {
            text: payloadText,
            lang: 'en',
            conv_id: convId,
            mode: overrideMode || settingsRef.current.mode,
            attachments: userMsg.attachments
          }
        })
      )
    },
    [input, attachments, createNewConversation]
  )

  useEffect(() => {
    if (!window.api?.onHotkeyAction) return
    return window.api.onHotkeyAction((action) => {
      if (action === 'voice') toggleRecording()
      if (action === 'screen') sendMessage('/screen Describe everything on my screen and help with any issue or task.')
    })
  }, [toggleRecording, sendMessage])

  const handleInterrupt = (): void => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify({ type: 'interrupt' }))
    }
    fetch(`${API_BASE}/interrupt`, { method: 'POST' }).catch(() => {})
    setIsSpeaking(false)
  }

  // ── File Upload / Drag-and-Drop ──
  const uploadFiles = async (files: FileList | File[]): Promise<void> => {
    for (const file of Array.from(files)) {
      const fd = new FormData()
      fd.append('file', file)
      fd.append('index_to_memory', indexUploads ? 'true' : 'false')
      try {
        const res = await fetch(`${API_BASE}/upload`, { method: 'POST', body: fd })
        if (res.ok) {
          const data: AttachmentMeta = await res.json()
          setAttachments((prev) => [...prev, data])
          if (data.indexed_chunks && data.indexed_chunks > 0) {
            pushToast({
              id: `idx-${Date.now()}`,
              level: 'info',
              title: 'Indexed into Second Brain',
              message: `${data.name} (${data.indexed_chunks} chunks)`,
              timestamp: new Date().toISOString()
            })
            loadMemories()
          }
        }
      } catch {
        pushToast({ id: `up-${Date.now()}`, level: 'critical', title: 'Upload Failed', message: file.name, timestamp: new Date().toISOString() })
      }
    }
  }

  // ── Drawer Mutations ──
  const updateSettings = async (patch: Partial<AstryxSettings>): Promise<void> => {
    setSettings((prev) => ({ ...prev, ...patch }))
    try {
      await fetchJSON('/settings', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ patch })
      })
    } catch {
      // ignore
    }
  }

  const busy = status === 'thinking' || status === 'tool' || status === 'swarm' || isSpeaking
  const slashMatches = input.startsWith('/') && !input.includes('\n') ? SLASH_COMMANDS.filter((s) => s.cmd.toLowerCase().startsWith(input.toLowerCase())) : []

  return (
    <div
      className={`omega-shell ${isDragging ? 'dragging' : ''}`}
      onDragOver={(e) => {
        e.preventDefault()
        setIsDragging(true)
      }}
      onDragLeave={() => setIsDragging(false)}
      onDrop={(e) => {
        e.preventDefault()
        setIsDragging(false)
        if (e.dataTransfer.files?.length) uploadFiles(e.dataTransfer.files)
      }}
    >
      <div className="bg-mesh" />
      <div className="bg-grid" />

      {/* Toasts */}
      {toasts.length > 0 && (
        <div className="toast-stack no-drag">
          {toasts.map((t) => (
            <div key={t.id} className={`toast level-${t.level}`}>
              <div>
                <strong>{t.title}</strong>
                <div className="toast-msg">{t.message}</div>
              </div>
              <button type="button" onClick={() => setToasts((prev) => prev.filter((x) => x.id !== t.id))}>
                ✕
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Top Frameless Titlebar */}
      <header className="titlebar">
        <div className="tb-left">
          <button type="button" className="tb-icon no-drag" onClick={() => setLeftOpen((v) => !v)} title="Toggle Threads">
            ☰
          </button>
          <span className={`tb-dot status-${status}`} />
          <span className="tb-brand">
            ASTRYX <span className="tb-badge">OMEGA V</span>
          </span>
          <span className="tb-sub">{statusDetail}</span>
        </div>

        <div className="tb-modes no-drag">
          {MODES.map((m) => (
            <button
              key={m.id}
              type="button"
              title={m.tip}
              className={`mode-pill ${settings.mode === m.id ? 'active' : ''} mode-${m.id}`}
              onClick={() => updateSettings({ mode: m.id })}
            >
              {m.label}
            </button>
          ))}
        </div>

        <div className="tb-right no-drag">
          <button
            type="button"
            className="tb-stat-chip"
            onClick={() => {
              setRightOpen(true)
              setDrawerTab('brain')
            }}
            title="Second Brain Memories"
          >
            🧠 {memoryStats?.total_memories ?? 0}
          </button>
          <button
            type="button"
            className="tb-stat-chip"
            onClick={() => {
              setRightOpen(true)
              setDrawerTab('core')
            }}
            title="CPU / RAM Telemetry"
          >
            ⚡ {telemetry ? `${Math.round(telemetry.cpu_percent)}%` : '—'}
          </button>
          <button
            type="button"
            className={`tb-icon ${rightOpen ? 'active' : ''}`}
            onClick={() => setRightOpen((v) => !v)}
            title="Toggle Intelligence Drawer"
          >
            ◫
          </button>
          <button
            type="button"
            className={`tb-icon ${isPinnedOnTop ? 'active' : ''}`}
            onClick={async () => {
              if (window.api?.toggleAlwaysOnTop) setIsPinnedOnTop(await window.api.toggleAlwaysOnTop())
            }}
            title="Pin Always on Top"
          >
            📌
          </button>
          <button type="button" className="tb-icon" onClick={() => window.api?.minimize?.()} title="Minimize">
            ─
          </button>
          <button type="button" className="tb-icon" onClick={() => window.api?.maximize?.()} title="Maximize">
            □
          </button>
          <button type="button" className="tb-icon close" onClick={() => window.api?.close?.()} title="Hide to Tray">
            ✕
          </button>
        </div>
      </header>

      {/* Main 3-Column Workspace */}
      <div className="workspace">
        {/* Left Thread Sidebar */}
        {leftOpen && (
          <aside className="left-rail no-drag">
            <button type="button" className="new-chat-btn" onClick={createNewConversation}>
              + NEW DIRECTIVE
            </button>
            <input
              className="rail-search"
              placeholder="Search chats..."
              value={convSearch}
              onChange={(e) => setConvSearch(e.target.value)}
            />
            <div className="conv-list">
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className={`conv-item ${c.id === activeConvId ? 'active' : ''}`}
                  onClick={() => openConversation(c.id)}
                >
                  <div className="conv-title">
                    {c.pinned ? '★ ' : ''}
                    {c.title}
                  </div>
                  <div className="conv-meta">
                    <span>{c.message_count} msgs</span>
                    <button
                      type="button"
                      className="conv-del"
                      title="Delete thread"
                      onClick={(e) => {
                        e.stopPropagation()
                        fetchJSON(`/conversations/${c.id}`, { method: 'DELETE' }).then(() => {
                          if (activeConvId === c.id) {
                            setActiveConvId(null)
                            setMessages([])
                          }
                          loadConversations(convSearch)
                        })
                      }}
                    >
                      ✕
                    </button>
                  </div>
                </div>
              ))}
              {conversations.length === 0 && <div className="empty-state">No saved threads yet.</div>}
            </div>

            <div className="rail-footer">
              <div className="rail-info">
                <span>{toolsCount} TOOLS</span>
                <span>{settings.local_only ? 'OFFLINE' : primaryModel.split('/').pop()}</span>
              </div>
              <div className="hotkey-hints">
                <span>Ctrl+Space: HUD</span>
                <span>Ctrl+Shift+S: Vision</span>
              </div>
            </div>
          </aside>
        )}

        {/* Center Command Deck */}
        <main className="command-deck">
          <div className="deck-orb-bar">
            <ReactorOrb status={status} audioLevel={audioLevel} onClick={toggleRecording} size={78} />
            <div className="deck-orb-meta">
              <div className="deck-state-label">{status.toUpperCase()}</div>
              <div className="deck-state-sub">
                {settings.mode.toUpperCase()} CORE • {memoryStats?.pinned_memories ?? 0} Pinned Identity Facts • {memoryStats?.graph_entities ?? 0} Graph Entities
              </div>
            </div>
          </div>

          <div className="chat-stream">
            {messages.length === 0 && !streamText && (
              <div className="hero-empty">
                <div className="hero-title">ASTRYX OMEGA ONLINE</div>
                <p className="hero-sub">
                  Persistent Hyper-Memory • 56 OS &amp; Web Tools • Live Screen Vision • Multi-Agent Swarm
                </p>
                <div className="hero-grid">
                  <button type="button" onClick={() => sendMessage('Give me a full live telemetry diagnostic report of CPU, RAM, disks, and top processes.')}>
                    💻 Full System Diagnostics
                  </button>
                  <button type="button" onClick={() => sendMessage('/screen Look at my screen and summarize what I am working on.')}>
                    👁 Inspect Live Screen
                  </button>
                  <button type="button" onClick={() => sendMessage('/research latest breakthroughs in autonomous AI agents 2026', 'omega')}>
                    🌐 Deep Web Research
                  </button>
                  <button type="button" onClick={() => sendMessage('Analyze the biggest risks and opportunities of building a local-first AI OS.', 'swarm')}>
                    🐝 Launch 3-Agent Swarm
                  </button>
                </div>
              </div>
            )}

            {messages.map((m) => (
              <div key={m.id} className={`msg-wrap role-${m.role}`}>
                <div className="msg-head">
                  <span className="msg-role">{m.role === 'user' ? settings.user_name || 'YOU' : 'ASTRYX OMEGA'}</span>
                  {m.model && <span className="msg-pill">{m.model.split('/').pop()}</span>}
                  {m.latency_ms ? <span className="msg-meta">{(m.latency_ms / 1000).toFixed(1)}s</span> : null}
                  <span className="msg-meta">{m.created_at.slice(11, 16)}</span>
                  {m.role === 'assistant' && (
                    <button
                      type="button"
                      className="msg-action"
                      onClick={() => (window.api?.copyText ? window.api.copyText(m.content) : navigator.clipboard?.writeText(m.content))}
                      title="Copy"
                    >
                      COPY
                    </button>
                  )}
                </div>

                {m.attachments && m.attachments.length > 0 && (
                  <div className="att-strip">
                    {m.attachments.map((a, i) =>
                      a.kind === 'image' && a.data_url ? (
                        <img key={i} src={a.data_url} alt={a.name} className="att-img" />
                      ) : (
                        <span key={i} className="att-chip">
                          📄 {a.name}
                        </span>
                      )
                    )}
                  </div>
                )}

                {m.reasoning && (
                  <details className="reason-box">
                    <summary>Neural Reasoning Trace</summary>
                    <pre>{m.reasoning}</pre>
                  </details>
                )}

                {m.tool_events && m.tool_events.length > 0 && (
                  <div className="tool-strip">
                    {m.tool_events.map((te) => {
                      const open = Boolean(expandedTools[te.id])
                      return (
                        <div key={te.id} className={`tool-chip status-${te.status || 'ok'}`}>
                          <button
                            type="button"
                            className="tool-chip-head"
                            onClick={() => setExpandedTools((prev) => ({ ...prev, [te.id]: !open }))}
                          >
                            <span>⚡ {te.tool}</span>
                            <span className="tool-ms">{te.duration_ms ?? 0}ms {open ? '▾' : '▸'}</span>
                          </button>
                          {open && (
                            <div className="tool-chip-body">
                              {te.args && <pre className="tool-json">{JSON.stringify(te.args, null, 2)}</pre>}
                              {te.result && <pre className="tool-out">{te.result}</pre>}
                            </div>
                          )}
                        </div>
                      )
                    })}
                  </div>
                )}

                <div className="msg-body">
                  {m.role === 'assistant' ? <MarkdownView content={m.content} /> : <p className="user-text">{m.content}</p>}
                </div>

                {m.memories_saved && m.memories_saved.length > 0 && (
                  <div className="mem-learned-row">
                    {m.memories_saved.map((ms, idx) => (
                      <span key={idx} className="mem-learned-chip">
                        🧠 Learned: {ms}
                      </span>
                    ))}
                  </div>
                )}
              </div>
            ))}

            {/* Live Execution In-Progress */}
            {(liveReasoning.length > 0 || liveTools.length > 0 || streamText) && (
              <div className="msg-wrap role-assistant live">
                <div className="msg-head">
                  <span className="msg-role">ASTRYX OMEGA (LIVE)</span>
                </div>
                {liveReasoning.length > 0 && (
                  <details className="reason-box" open>
                    <summary>Active Thought Stream</summary>
                    <pre>{liveReasoning.join('\n\n')}</pre>
                  </details>
                )}
                {liveTools.length > 0 && (
                  <div className="tool-strip">
                    {liveTools.map((te) => (
                      <div key={te.id} className={`tool-chip status-${te.status || 'running'}`}>
                        <div className="tool-chip-head">
                          <span>⚡ {te.tool}</span>
                          <span className="tool-ms">{te.status === 'running' ? 'RUNNING...' : `${te.duration_ms ?? 0}ms`}</span>
                        </div>
                        {te.image && <img src={te.image} alt="Vision capture" className="tool-vision-img" />}
                        {te.result && <pre className="tool-out">{te.result.slice(0, 600)}</pre>}
                      </div>
                    ))}
                  </div>
                )}
                {streamText && (
                  <div className="msg-body">
                    <MarkdownView content={streamText} />
                    <span className="cursor-bar">▌</span>
                  </div>
                )}
              </div>
            )}
            <div ref={messagesEndRef} />
          </div>

          {/* Quick Directives Bar */}
          <div className="quick-bar no-drag">
            <button type="button" onClick={() => sendMessage('/screen Describe my screen and spot any issues.')}>
              👁 Vision
            </button>
            <button type="button" onClick={() => sendMessage('/research latest AI breakthroughs 2026')}>
              🌐 Research
            </button>
            <button type="button" onClick={() => sendMessage('Give me live CPU, RAM, disk, and battery stats.')}>
              💻 Specs
            </button>
            <button type="button" onClick={() => sendMessage('Fetch top breaking tech and AI news.')}>
              📰 News
            </button>
            <button type="button" onClick={() => sendMessage('What is the weather forecast today?')}>
              🌦 Weather
            </button>
            <button type="button" onClick={() => sendMessage('List all open windows and top 8 RAM processes.')}>
              🪟 Windows
            </button>
            <button type="button" onClick={() => sendMessage('What do you remember about me? List memories and graph facts.')}>
              🧠 Recall
            </button>
          </div>

          {/* Pending Attachments */}
          {attachments.length > 0 && (
            <div className="pending-atts">
              {attachments.map((a, i) => (
                <div key={i} className="pending-chip">
                  <span>{a.kind === 'image' ? '🖼' : '📄'} {a.name}</span>
                  <button type="button" onClick={() => setAttachments((prev) => prev.filter((_, idx) => idx !== i))}>
                    ✕
                  </button>
                </div>
              ))}
              <label className="inline-check">
                <input type="checkbox" checked={indexUploads} onChange={(e) => setIndexUploads(e.target.checked)} /> Index docs to Brain
              </label>
            </div>
          )}

          {/* Slash Command Palette */}
          {slashMatches.length > 0 && (
            <div className="slash-menu">
              {slashMatches.map((sc) => (
                <button key={sc.cmd} type="button" onClick={() => setInput(sc.cmd)}>
                  <strong>{sc.cmd.trim()}</strong>
                  <span>{sc.desc}</span>
                </button>
              ))}
            </div>
          )}

          {/* Command Composer */}
          <footer className="composer no-drag">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              onChange={(e) => {
                if (e.target.files?.length) uploadFiles(e.target.files)
                e.target.value = ''
              }}
            />
            <button type="button" className="cmp-btn" onClick={() => fileInputRef.current?.click()} title="Attach PDF, DOCX, XLSX, Code, or Image">
              📎
            </button>
            <button
              type="button"
              className={`cmp-btn ${isRecording ? 'rec' : ''}`}
              onClick={toggleRecording}
              title="Voice Input (Ctrl+Shift+Space)"
            >
              {isRecording ? '⏹' : '🎙'}
            </button>
            <button
              type="button"
              className={`cmp-btn ${!settings.tts_enabled ? 'muted' : ''}`}
              onClick={() => updateSettings({ tts_enabled: !settings.tts_enabled })}
              title={settings.tts_enabled ? 'Mute Neural Voice' : 'Unmute Neural Voice'}
            >
              {settings.tts_enabled ? '🔊' : '🔇'}
            </button>

            <textarea
              className="composer-input"
              rows={1}
              placeholder="Command Astryx Omega... (type / for modes, drop files, or press Enter)"
              value={input}
              onChange={(e) => setInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey) {
                  e.preventDefault()
                  sendMessage()
                }
              }}
            />

            {busy ? (
              <button type="button" className="stop-btn" onClick={handleInterrupt}>
                ■ STOP
              </button>
            ) : (
              <button
                type="button"
                className="send-btn"
                disabled={(!input.trim() && attachments.length === 0) || status === 'offline'}
                onClick={() => sendMessage()}
              >
                TRANSMIT ➔
              </button>
            )}
          </footer>
        </main>

        {/* Right Intelligence Drawer */}
        {rightOpen && (
          <RightDrawer
            activeTab={drawerTab}
            onTabChange={setDrawerTab}
            onClose={() => setRightOpen(false)}
            memories={memories}
            memoryStats={memoryStats}
            graph={graph}
            memSearch={memSearch}
            onMemSearchChange={setMemSearch}
            memCategory={memCategory}
            onMemCategoryChange={setMemCategory}
            onAddMemory={async (text, category, importance, pinned) => {
              await fetchJSON('/memories', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text, category, importance, pinned })
              })
              loadMemories()
            }}
            onTogglePinMemory={async (m) => {
              await fetchJSON(`/memories/${m.id}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ pinned: !m.pinned })
              })
              loadMemories()
            }}
            onDeleteMemory={async (id) => {
              await fetchJSON(`/memories/${id}`, { method: 'DELETE' })
              loadMemories()
            }}
            onDeleteEntity={async (id) => {
              await fetchJSON(`/graph/entity/${encodeURIComponent(id)}`, { method: 'DELETE' })
              loadMemories()
            }}
            onScanKB={async () => {
              const res = await fetchJSON('/kb/scan', { method: 'POST' })
              pushToast({ id: `kb-${Date.now()}`, level: 'info', title: 'Knowledge Base Scanned', message: `${res.files} files, ${res.chunks} new chunks`, timestamp: new Date().toISOString() })
              loadMemories()
            }}
            onExportMemories={async () => {
              const data = await fetchJSON('/memories/export')
              const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' })
              const a = document.createElement('a')
              a.href = URL.createObjectURL(blob)
              a.download = `astryx-second-brain-${new Date().toISOString().slice(0, 10)}.json`
              a.click()
            }}
            telemetry={telemetry}
            cpuHistory={cpuHistory}
            ramHistory={ramHistory}
            processes={processes}
            windows={windows}
            alerts={alerts}
            auditLogs={auditLogs}
            onKillProcess={async (pid) => {
              const res = await fetchJSON(`/processes/${pid}/kill`, { method: 'POST' })
              pushToast({ id: `kp-${Date.now()}`, level: 'info', title: 'Process Action', message: res.result, timestamp: new Date().toISOString() })
              loadCoreData()
            }}
            onRefreshCore={loadCoreData}
            tasks={tasks}
            reminders={reminders}
            onAddTask={async (title, priority) => {
              await fetchJSON('/tasks', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ title, priority })
              })
              loadOpsData()
            }}
            onToggleTask={async (t) => {
              await fetchJSON(`/tasks/${t.id}`, {
                method: 'PATCH',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ status: t.status === 'done' ? 'open' : 'done' })
              })
              loadOpsData()
            }}
            onDeleteTask={async (id) => {
              await fetchJSON(`/tasks/${id}`, { method: 'DELETE' })
              loadOpsData()
            }}
            onAddReminder={async (message, when, repeat) => {
              try {
                await fetchJSON('/reminders', {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ message, when, repeat })
                })
                loadOpsData()
              } catch {
                pushToast({ id: `re-${Date.now()}`, level: 'critical', title: 'Invalid Time', message: 'Use e.g. "in 15 minutes", "18:30", or ISO timestamp.', timestamp: new Date().toISOString() })
              }
            }}
            onDeleteReminder={async (id) => {
              await fetchJSON(`/reminders/${id}`, { method: 'DELETE' })
              loadOpsData()
            }}
            settings={settings}
            voiceProfiles={voiceProfiles}
            onUpdateSettings={updateSettings}
            onTestVoice={() => {
              fetch(`${API_BASE}/tts/test`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ text: 'Astryx Omega Mark Five online. All fifty-six sovereign systems and persistent memory cores are operational.' })
              }).catch(() => {})
            }}
          />
        )}
      </div>

      {isDragging && <div className="drop-overlay">Drop PDF, DOCX, XLSX, Code, or Images to analyze with Astryx Omega</div>}
    </div>
  )
}
