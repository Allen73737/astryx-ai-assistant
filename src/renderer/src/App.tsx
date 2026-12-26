import { lazy, Suspense, useEffect, useState } from 'react'
import { motion } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'
import { useWebSocket } from '@/hooks/useWebSocket'
import { useVoiceCapture, toggleDictation } from '@/hooks/useVoiceCapture'
import { useFaceTracking } from '@/hooks/useFaceTracking'
import { useVoiceShortcuts } from '@/hooks/useVoiceShortcuts'
import { TopBar } from '@/components/core/TopBar'
import { Orb } from '@/components/core/Orb'
import { Conversation } from '@/components/core/Conversation'
import { BottomBar } from '@/components/panels/BottomBar'
import { FaceHUD } from '@/components/core/FaceHUD'
import { HudFrame } from '@/components/core/HudFrame'
import { DictationOverlay } from '@/components/DictationOverlay'
import { CommandPalette } from '@/components/core/CommandPalette'
import { SentinelToasts } from '@/components/core/SentinelToasts'
import { ApprovalDialog } from '@/components/core/ApprovalDialog'
import { RecordingBanner } from '@/components/core/RecordingBanner'

// The tool panels are large (thousands of lines, many live widgets) and closed by default,
// so they are only downloaded/parsed the first time the drawer opens.
const RightPanel = lazy(() => import('@/components/panels/RightPanel').then((m) => ({ default: m.RightPanel })))
const LeftPanel = lazy(() => import('@/components/panels/LeftPanel').then((m) => ({ default: m.LeftPanel })))

function App(): React.JSX.Element {
  const setBackendConfig = useJarvisStore((s) => s.setBackendConfig)
  const loadVoicesFromStorage = useJarvisStore((s) => s.loadVoicesFromStorage)
  const pendingPermissionRequest = useJarvisStore((s) => s.pendingPermissionRequest)
  const stealthMode = useJarvisStore((s) => s.stealthMode)
  const activeTheme = useJarvisStore((s) => s.activeTheme)
  const hasMessages = useJarvisStore((s) => s.messages.some((m) => m.role !== 'system'))
  const [initialized, setInitialized] = useState(false)

  /* Initialize backend config from Electron IPC */
  useEffect(() => {
    async function init(): Promise<void> {
      try {
        if (window.jarvis) {
          const config = await window.jarvis.getBackendConfig()
          setBackendConfig(config.httpUrl, config.wsUrl)
        }
      } catch (err) {
        console.warn('Running outside Electron, using defaults', err)
      }
      setInitialized(true)
    }
    init()
  }, [setBackendConfig])

  /* Global voice shortcut from the main process */
  useEffect(() => {
    if (window.jarvis?.onVoiceToggle) {
      return window.jarvis.onVoiceToggle(() => {
        useJarvisStore.getState().sendWsMessage('manual_voice_toggle', {})
      })
    }
  }, [])

  /* Dedicated summon hotkey (Ctrl+Alt+A by default): greet and listen, or end the conversation.
     On a cold start the backend may still be booting, so wait for the socket instead of dropping it. */
  useEffect(() => {
    const whenConnected = (send: () => void, tries = 90): void => {
      if (useJarvisStore.getState().connectionStatus === 'connected') send()
      else if (tries > 0) setTimeout(() => whenConnected(send, tries - 1), 1000)
    }
    const offSummon = window.jarvis?.onSummon?.(() => {
      whenConnected(() => useJarvisStore.getState().sendWsMessage('summon', {}))
    })
    /* Ctrl+Alt+S: the main process already captured the screen (with Astryx hidden) */
    const offScreen = window.jarvis?.onScreenHelp?.((path) => {
      whenConnected(() => useJarvisStore.getState().sendWsMessage('screen_help', { path, question: '' }))
    })
    const offDictate = window.jarvis?.onDictate?.(toggleDictation)
    return () => { offSummon?.(); offScreen?.(); offDictate?.() }
  }, [])

  useEffect(() => {
    loadVoicesFromStorage()
  }, [loadVoicesFromStorage])

  useWebSocket()
  useVoiceCapture()
  useFaceTracking()   // idle unless AR mode is switched on
  useVoiceShortcuts()

  if (!initialized) {
    return <div className="app-shell-bg h-full w-full" />
  }

  return (
    <div className={`app-shell-bg theme-${activeTheme} relative flex h-[100vh] w-[100vw] flex-col overflow-hidden font-body text-white`} id="astryx-root">
      <HudFrame />
      <TopBar />

      <div className="relative z-10 flex min-h-0 flex-1">
        <main className="flex min-h-0 min-w-0 flex-1 flex-col items-center">
          <motion.div
            layout
            transition={{ duration: 0.35, ease: [0.16, 1, 0.3, 1] }}
            className={`flex shrink-0 justify-center ${hasMessages ? 'pt-0 pb-1' : 'pt-[2vh] pb-4'}`}
          >
            <Orb compact={hasMessages} />
          </motion.div>
          <div className="min-h-0 w-full max-w-3xl flex-1 px-4">
            <Conversation />
          </div>
          <BottomBar />
        </main>

        <ToolsDrawer />
      </div>

      <DictationOverlay />
      <FaceHUD />
      <SentinelToasts />
      <CommandPalette />
      <ApprovalDialog />
      <RecordingBanner />

      {stealthMode && (
        <div className="pointer-events-none absolute top-14 left-1/2 z-[60] -translate-x-1/2 rounded-full border border-white/15 bg-black/70 px-3 py-1 text-[11px] text-white/70">
          Stealth mode — hidden from screen capture
        </div>
      )}

      {pendingPermissionRequest && (
        <WebcamPermissionDialog
          onResolve={(allowed) => {
            useJarvisStore.getState().sendWsMessage('webcam_permission_response', {
              session_id: pendingPermissionRequest.sessionId,
              allowed,
            })
            useJarvisStore.getState().setPendingPermissionRequest(null)
          }}
        />
      )}
    </div>
  )
}

/* ═══════════════════ TOOLS DRAWER ═══════════════════ */

function ToolsDrawer(): React.JSX.Element | null {
  const open = useJarvisStore((s) => s.toolsOpen)
  const setOpen = useJarvisStore((s) => s.setToolsOpen)
  const expanded = useJarvisStore((s) => s.isRightExpanded)
  const [section, setSection] = useState<'tools' | 'system'>('tools')
  const [everOpened, setEverOpened] = useState(false)

  useEffect(() => {
    if (open) setEverOpened(true)
  }, [open])

  if (!everOpened) return null

  return (
    <aside
      className={`ui-drawer absolute inset-y-0 right-0 z-40 flex flex-col border-l border-[var(--ui-border)] bg-[var(--ui-bg)]/97 shadow-[-20px_0_60px_rgba(0,0,0,0.5)] transition-transform duration-300 ease-out ${
        open ? 'translate-x-0' : 'pointer-events-none translate-x-full'
      }`}
      style={{ width: expanded ? 'min(1100px, 80vw)' : 'min(620px, 92vw)' }}
      aria-hidden={!open}
    >
      <div className="flex h-11 shrink-0 items-center justify-between border-b border-white/10 px-3">
        <div className="flex gap-1">
          {(['tools', 'system'] as const).map((s) => (
            <button
              key={s}
              onClick={() => setSection(s)}
              className={`cursor-pointer rounded-lg px-3 py-1 text-[13px] capitalize ${
                section === s ? 'bg-white/10 text-white' : 'text-white/50 hover:text-white'
              }`}
            >
              {s}
            </button>
          ))}
        </div>
        <button onClick={() => setOpen(false)} className="cursor-pointer rounded-lg px-2 py-1 text-white/60 hover:bg-white/10 hover:text-white" title="Close tools">
          ✕
        </button>
      </div>
      <div className="min-h-0 flex-1 p-2">
        <Suspense fallback={<div className="p-6 text-sm text-white/40">Loading…</div>}>
          {section === 'tools' ? <RightPanel /> : <LeftPanel />}
        </Suspense>
      </div>
    </aside>
  )
}

/* ═══════════════════ WEBCAM PERMISSION ═══════════════════ */

function WebcamPermissionDialog({ onResolve }: { onResolve: (allowed: boolean) => void }): React.JSX.Element {
  const [countdown, setCountdown] = useState(30)
  useEffect(() => {
    const timer = setInterval(() => {
      setCountdown((prev) => {
        if (prev <= 1) {
          clearInterval(timer)
          onResolve(false)
          return 0
        }
        return prev - 1
      })
    }, 1000)
    return () => clearInterval(timer)
  }, [onResolve])

  return (
    <div className="fixed inset-0 z-[999] flex items-center justify-center bg-black/70">
      <div className="panel-luxury w-[360px] space-y-4 p-6 text-center">
        <h3 className="text-base font-semibold text-white">Allow camera access?</h3>
        <p className="text-sm text-white/60">Astryx wants to use your webcam briefly for facial emotion scanning.</p>
        <p className="text-xs text-white/40">Closes automatically in {countdown}s</p>
        <div className="flex gap-3">
          <button onClick={() => onResolve(false)} className="flex-1 cursor-pointer rounded-lg border border-white/15 py-2 text-sm text-white/80 hover:bg-white/5">
            Deny
          </button>
          <button onClick={() => onResolve(true)} className="flex-1 cursor-pointer rounded-lg bg-[var(--color-astryx-cyan)] py-2 text-sm font-medium text-black">
            Allow
          </button>
        </div>
      </div>
    </div>
  )
}

export default App
