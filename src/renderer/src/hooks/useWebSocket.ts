import { useEffect, useRef, useCallback } from 'react'
import { useJarvisStore, type AgentStep, type SentinelAlert, type ApprovalRequest, type BackgroundJob, type LocalModelState } from '@/stores/jarvis.store'

/** WebSocket message envelope */
interface WSMessage {
  type: string
  payload: Record<string, unknown>
  timestamp: number
  id: string
}

const RECONNECT_DELAY_MS = 3000
const MAX_RECONNECT_ATTEMPTS = 9999

export function useWebSocket(): void {
  const wsRef = useRef<WebSocket | null>(null)
  const reconnectAttempts = useRef(0)
  const reconnectTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const wsUrl = useJarvisStore((s) => s.wsUrl)
  const setWs = useJarvisStore((s) => s.setWs)
  const setConnectionStatus = useJarvisStore((s) => s.setConnectionStatus)
  const setOrbState = useJarvisStore((s) => s.setOrbState)
  const addMessage = useJarvisStore((s) => s.addMessage)
  const updateMessage = useJarvisStore((s) => s.updateMessage)
  const setCurrentModel = useJarvisStore((s) => s.setCurrentModel)
  const setSwapProgress = useJarvisStore((s) => s.setSwapProgress)
  const addTask = useJarvisStore((s) => s.addTask)
  const updateTask = useJarvisStore((s) => s.updateTask)
  const setMetrics = useJarvisStore((s) => s.setMetrics)

  const handleMessage = useCallback(
    (event: MessageEvent) => {
      try {
        const msg: WSMessage = JSON.parse(event.data)

        switch (msg.type) {
          case 'chat_response': {
            const { id, content, model, done } = msg.payload as {
              id: string
              content: string
              model: string
              done: boolean
            }
            if (done) {
              if (model && model.includes('/')) setCurrentModel(model)  // real LLM ids look like "openai/gpt-oss-20b"
              const existing = useJarvisStore.getState().messages.find((m) => m.id === id)
              if (!existing) {
                addMessage({
                  id,
                  role: 'assistant',
                  content,
                  timestamp: msg.timestamp,
                  model,
                  isStreaming: false
                })
              } else {
                updateMessage(id, content, false)
              }
              // Text generation is complete — return to standby so input re-enables,
              // unless the voice is still talking (the backend's 'status' event ends that).
              if (useJarvisStore.getState().orbState !== 'speaking') setOrbState('standby')
            } else {
              /* Streaming — check if message exists */
              const existing = useJarvisStore.getState().messages.find((m) => m.id === id)
              if (!existing) {
                addMessage({
                  id,
                  role: 'assistant',
                  content,
                  timestamp: msg.timestamp,
                  model,
                  isStreaming: true
                })
                // Use 'processing' for text generation — but never downgrade 'speaking',
                // which keeps the mic muted while TTS audio plays
                if (useJarvisStore.getState().orbState !== 'speaking') setOrbState('processing')
              } else {
                updateMessage(id, content, true)
              }
            }
            break
          }

          case 'model_swap': {
            const { model, progress, status } = msg.payload as {
              model: string
              progress: number
              status: string
            }
            setSwapProgress(progress)
            if (status === 'complete') {
              setCurrentModel(model)
              setOrbState('standby')
            } else {
              setOrbState('model_swap')
            }
            break
          }

          case 'task_update': {
            const task = msg.payload as {
              id: string
              label: string
              model: string
              progress: number
              status: 'pending' | 'running' | 'completed' | 'failed'
            }
            const existing = useJarvisStore.getState().tasks.find((t) => t.id === task.id)
            if (!existing) {
              // A new request starts: the agent timeline belongs to it alone
              if (task.status === 'running') useJarvisStore.getState().clearAgentSteps()
              addTask({ ...task, startedAt: msg.timestamp })
            } else {
              updateTask(task.id, task)
            }
            break
          }

          case 'status': {
            const { orb_state, memory } = msg.payload as { orb_state: string, memory?: { status: any, nodes: number } }
            if (orb_state) {
              setOrbState(
                orb_state as
                  | 'standby'
                  | 'listening'
                  | 'processing'
                  | 'speaking'
                  | 'executing'
                  | 'error'
              )
            }
            if (memory) {
              useJarvisStore.getState().setMemoryStatus(memory)
            }
            break
          }

          case 'metrics': {
            setMetrics(msg.payload)
            if (msg.payload.isAdmin !== undefined) {
              useJarvisStore.getState().setAdmin(!!msg.payload.isAdmin)
            }
            break
          }

          case 'webcam_permission_request': {
            const { session_id } = msg.payload as { session_id: string }
            useJarvisStore.getState().setPendingPermissionRequest({ sessionId: session_id })
            import('@/utils/AudioEngine').then(({ audioEngine }) => {
              audioEngine.playScanning()
            })
            break
          }

          case 'tool_result': {
            const { tag, result, error, requestId } = msg.payload as {
              tag: string
              result?: string
              error?: string
              requestId?: string
            }
            if (tag) {
              const resText = error ? `Error: ${error}` : (result || '')
              useJarvisStore.getState().setTrackerData(tag, resText)
              useJarvisStore.getState().setLastToolResult({
                requestId: requestId || '',
                tag,
                result: result || '',
                error,
                timestamp: msg.timestamp
              })
            }
            break
          }

          case 'error': {
            const { message } = msg.payload as { message: string }
            addMessage({
              id: crypto.randomUUID(),
              role: 'assistant',
              content: `Error: ${message}`,
              timestamp: msg.timestamp
            })
            setOrbState('error')
            setTimeout(() => setOrbState('standby'), 3000)
            break
          }

          case 'approval_request': {
            const req = msg.payload as unknown as ApprovalRequest
            useJarvisStore.getState().setApprovals((list) => (list.some((a) => a.id === req.id) ? list : [...list, req]))
            break
          }

          case 'approval_resolved': {
            const { id } = msg.payload as { id: string }
            useJarvisStore.getState().setApprovals((list) => list.filter((a) => a.id !== id))
            break
          }

          case 'connectivity': {
            useJarvisStore.getState().setOnline(!!(msg.payload as { online: boolean }).online)
            break
          }

          case 'admin_status': {
            const { on, seconds_left } = msg.payload as { on: boolean; seconds_left: number }
            useJarvisStore.getState().setAdminUntil(on ? Date.now() + seconds_left * 1000 : 0)
            break
          }

          case 'local_model': {
            useJarvisStore.getState().setLocalModel(msg.payload as unknown as LocalModelState)
            break
          }

          case 'jobs_data': {
            useJarvisStore.getState().setJobs((msg.payload as { jobs: BackgroundJob[] }).jobs)
            break
          }

          case 'history_restore': {
            // After a restart, show where the conversation left off (only into an empty chat)
            const { turns } = msg.payload as { turns: { ts: number; role: 'user' | 'assistant'; content: string }[] }
            const st = useJarvisStore.getState()
            if (turns?.length && !st.messages.some((m) => m.role !== 'system')) {
              st.setMessages(turns.map((t, i) => ({
                id: `restored-${i}-${t.ts}`, role: t.role, content: t.content, timestamp: t.ts * 1000,
              })))
            }
            break
          }

          case 'agent_step': {
            useJarvisStore.getState().upsertAgentStep(msg.payload as unknown as Omit<AgentStep, 'startedAt'>)
            break
          }

          case 'sentinel_alert': {
            const alert = msg.payload as unknown as SentinelAlert
            useJarvisStore.getState().pushSentinelAlert(alert)
            // Info alerts ("back online") clear themselves; warnings stay until dismissed
            if (alert.level === 'info') setTimeout(() => useJarvisStore.getState().dismissSentinelAlert(alert.id), 8000)
            break
          }

          case 'emotion': {
            useJarvisStore.getState().setEmotion((msg.payload as { emotion: string }).emotion)
            break
          }

          case 'capture_screen_request': {
            // Backend asked to see the screen ("look at my screen") — capture with Astryx hidden
            const { question } = (msg.payload || {}) as { question?: string }
            window.jarvis?.captureScreen?.().then((path) => {
              useJarvisStore.getState().sendWsMessage('screen_help', { path, question: question || '' })
            })
            break
          }

          case 'routine_fired': {
            // Scheduled routine / reminder → desktop notification even when Astryx is hidden
            const { title, body } = msg.payload as { title: string; body?: string }
            try {
              new Notification(title, { body: body || '', silent: true })
            } catch {
              // notifications unavailable
            }
            break
          }

          case 'wake_up': {
            if (window.jarvis && window.jarvis.showWindow) {
              window.jarvis.showWindow()
            }
            setOrbState('listening')
            break
          }

          case 'voice_transcription': {
            const { text } = msg.payload as { text: string }
            addMessage({
              id: crypto.randomUUID(),
              role: 'user',
              content: text,
              timestamp: msg.timestamp
            })
            break
          }

          case 'tts_start': {
            setOrbState('speaking')
            break
          }

          case 'tts_playback_complete': {
            // State is now explicitly managed by the backend's 'status' event
            break
          }

          case 'conversation_started': {
            setOrbState('listening')
            break
          }

          case 'conversation_ended': {
            setOrbState('standby')
            break
          }

          case 'news_update': {
            const data = msg.payload as any
            useJarvisStore.getState().setNewsData(data)
            useJarvisStore.getState().setActiveTab('news')
            useJarvisStore.getState().setIsRightExpanded(true)
            import('@/utils/AudioEngine').then(({ audioEngine }) => {
              audioEngine.playSuccess()
            })
            break
          }

          case 'ide_dir_result': {
            const res = msg.payload as any
            if (res.success && res.items) {
              useJarvisStore.getState().setIdeFileTree(res.items)
              if (res.path) useJarvisStore.getState().setIdeCurrentPath(res.path)
            }
            break
          }

          case 'ide_file_result': {
            const res = msg.payload as any
            if (res.success) {
              useJarvisStore.getState().setIdeActiveFile({
                path: res.path,
                name: res.name,
                content: res.content,
                lines: res.lines
              })
            }
            break
          }

          case 'ide_write_result': {
            import('@/utils/AudioEngine').then(({ audioEngine }) => {
              audioEngine.playSuccess()
            })
            break
          }

          case 'ide_exec_result': {
            const res = msg.payload as any
            useJarvisStore.getState().addIdeTerminalLog({
              command: res.command || 'unknown',
              stdout: res.stdout || '',
              stderr: res.stderr || '',
              exitCode: res.exitCode !== undefined ? res.exitCode : 0,
              durationMs: res.durationMs || 0,
              time: new Date().toLocaleTimeString()
            })
            break
          }

          case 'ide_git_status_result': {
            const res = msg.payload as any
            if (res.success) {
              const prev = useJarvisStore.getState().ideGitState || { branch: '', files: [], commits: [] }
              useJarvisStore.getState().setIdeGitState({ ...prev, branch: res.branch || '', files: res.files || [] })
            }
            break
          }

          case 'ide_git_log_result': {
            const res = msg.payload as any
            if (res.success) {
              const prev = useJarvisStore.getState().ideGitState || { branch: '', files: [], commits: [] }
              useJarvisStore.getState().setIdeGitState({ ...prev, commits: res.commits || [] })
            }
            break
          }

          case 'ide_ai_result': {
            const res = msg.payload as any
            if (res.success) {
              useJarvisStore.getState().setIdeAiResult({
                action: res.action,
                result: res.result,
                language: res.language
              })
              import('@/utils/AudioEngine').then(({ audioEngine }) => {
                audioEngine.playElevate()
              })
            }
            break
          }

          case 'ide_swarm_result': {
            const res = msg.payload as any
            if (res.success) {
              useJarvisStore.getState().setIdeSwarmResult({
                task: res.task,
                swarm: res.swarm
              })
              import('@/utils/AudioEngine').then(({ audioEngine }) => {
                audioEngine.playSuccess()
              })
            }
            break
          }

          default:
            console.log('[WS] Unknown message type:', msg.type)
        }
      } catch (err) {
        console.error('[WS] Failed to parse message:', err)
      }
    },
    [addMessage, addTask, setCurrentModel, setMetrics, setOrbState, setSwapProgress, updateMessage, updateTask]
  )

  const connect = useCallback(() => {
    if (wsRef.current?.readyState === WebSocket.OPEN) return

    setConnectionStatus('connecting')
    const ws = new WebSocket(wsUrl)

    ws.onopen = () => {
      console.log('[WS] Connected to backend')
      setConnectionStatus('connected')
      setWs(ws)
      reconnectAttempts.current = 0
    }

    ws.onmessage = handleMessage

    ws.onerror = () => {
      console.error('[WS] Connection error')
      setConnectionStatus('error')
    }

    ws.onclose = () => {
      console.log('[WS] Connection closed')
      setConnectionStatus('disconnected')
      setWs(null)
      wsRef.current = null

      /* Auto-reconnect */
      if (reconnectAttempts.current < MAX_RECONNECT_ATTEMPTS) {
        reconnectAttempts.current += 1
        const delay = RECONNECT_DELAY_MS * Math.min(reconnectAttempts.current, 5)
        console.log(`[WS] Reconnecting in ${delay}ms (attempt ${reconnectAttempts.current})`)
        reconnectTimer.current = setTimeout(connect, delay)
      }
    }

    wsRef.current = ws
  }, [wsUrl, handleMessage, setConnectionStatus, setWs])

  useEffect(() => {
    connect()

    return () => {
      if (reconnectTimer.current) {
        clearTimeout(reconnectTimer.current)
      }
      if (wsRef.current) {
        wsRef.current.close()
      }
    }
  }, [connect])
}
