import { useState, useRef, lazy, Suspense } from 'react'
import { AnimatePresence } from 'framer-motion'
import { useJarvisStore } from '@/stores/jarvis.store'
import { audioEngine } from '@/utils/AudioEngine'
import { resumeAudioContext } from '@/hooks/useVoiceCapture'
import { useMalayalamTyping } from '@/hooks/useMalayalamTyping'

// Voice settings (incl. the voice-training studio) is big and rarely opened — load on demand
const VoiceSettings = lazy(() => import('@/components/voice/VoiceSettings').then((m) => ({ default: m.VoiceSettings })))

function RoundButton({ onClick, title, active, children }: {
  onClick: () => void; title: string; active?: boolean; children: React.ReactNode
}): React.JSX.Element {
  return (
    <button
      onClick={onClick}
      title={title}
      aria-label={title}
      className={`flex h-10 w-10 shrink-0 cursor-pointer items-center justify-center rounded-full transition-colors ${
        active ? 'bg-[var(--color-astryx-cyan)] text-black' : 'text-white/60 hover:bg-white/10 hover:text-white'
      }`}
    >
      {children}
    </button>
  )
}

export function BottomBar(): React.JSX.Element {
  const [input, setInput] = useState('')
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const sendWsMessage = useJarvisStore((s) => s.sendWsMessage)
  const addMessage = useJarvisStore((s) => s.addMessage)
  const orbState = useJarvisStore((s) => s.orbState)
  const connected = useJarvisStore((s) => s.connectionStatus === 'connected')
  const isAgentActive = useJarvisStore((s) => s.isAgentActive)
  const voiceSettingsOpen = useJarvisStore((s) => s.voiceSettingsOpen)
  const setVoiceSettingsOpen = useJarvisStore((s) => s.setVoiceSettingsOpen)
  const selectedVoice = useJarvisStore((s) => s.selectedVoice)
  const setSelectedVoice = useJarvisStore((s) => s.setSelectedVoice)
  const isMl = selectedVoice.startsWith('ml-IN')
  const listening = orbState === 'listening'

  const typing = useMalayalamTyping(input, setInput)
  const submitting = useRef(false)

  const submit = async (): Promise<void> => {
    if (!input.trim() || isAgentActive || submitting.current) return
    submitting.current = true
    const text = await typing.finalize(input.trim()).finally(() => { submitting.current = false })
    addMessage({ id: crypto.randomUUID(), role: 'user', content: text, timestamp: Date.now() })
    sendWsMessage('chat', { message: text })
    setInput('')
    if (inputRef.current) inputRef.current.style.height = 'auto'
  }

  return (
    <div className="flex w-full flex-col items-center px-4 pb-5">
      {typing.suggestions && (
        <div className="mb-2 flex w-full max-w-3xl flex-wrap gap-1.5" role="group" aria-label="Other spellings of the last word">
          {typing.suggestions.options.map((option) => (
            <button
              key={option}
              onClick={() => { typing.pick(option); inputRef.current?.focus() }}
              className={`cursor-pointer rounded-full border px-3 py-1 text-[14px] transition-colors ${
                option === typing.suggestions?.current
                  ? 'border-[var(--color-astryx-cyan)]/60 text-white'
                  : 'border-white/10 text-white/60 hover:border-white/30 hover:text-white'
              }`}
            >
              {option}
            </button>
          ))}
        </div>
      )}
      <div className="flex w-full max-w-3xl items-end gap-1.5 rounded-2xl border border-white/10 bg-[#0b111c]/90 p-1.5 shadow-[0_10px_40px_rgba(0,0,0,0.45)] focus-within:border-[var(--color-astryx-cyan)]/50">
        <RoundButton
          title={listening ? 'Stop listening' : 'Start talking'}
          active={listening}
          onClick={() => { resumeAudioContext(); sendWsMessage('manual_voice_toggle', {}) }}
        >
          <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <path d="M12 2a3 3 0 0 0-3 3v7a3 3 0 0 0 6 0V5a3 3 0 0 0-3-3Z" />
            <path d="M19 10v2a7 7 0 0 1-14 0v-2" />
            <line x1="12" x2="12" y1="19" y2="22" />
          </svg>
        </RoundButton>

        <textarea
          ref={inputRef}
          rows={1}
          value={input}
          disabled={isAgentActive}
          placeholder={connected ? (isMl ? 'Message Astryx… (മലയാളത്തിലും ചോദിക്കാം)' : 'Message Astryx…') : 'Waiting for backend…'}
          onChange={(e) => {
            setInput(e.target.value)
            typing.onTyped(e.target.value, e.target.selectionStart)
            e.target.style.height = 'auto'
            e.target.style.height = `${Math.min(e.target.scrollHeight, 160)}px`
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit() }
          }}
          className="custom-scrollbar max-h-40 flex-1 resize-none bg-transparent px-2 py-2.5 text-[15px] leading-normal text-white outline-none placeholder:text-white/35"
        />

        <button
          onClick={() => { typing.toggle(); inputRef.current?.focus() }}
          aria-pressed={typing.enabled}
          title={typing.enabled
            ? 'Malayalam typing is on: write njan, get ഞാൻ. Click to turn off.'
            : 'Type in Malayalam using English letters (words are converted by Google Input Tools)'}
          className={`mb-1 h-8 shrink-0 cursor-pointer rounded-full border px-3 text-[14px] transition-colors ${
            typing.enabled
              ? 'border-[var(--color-astryx-cyan)] text-[var(--color-astryx-cyan)]'
              : 'border-white/10 text-white/70 hover:border-white/30 hover:text-white'
          }`}
        >
          അ
        </button>

        <button
          onClick={() => {
            const next = isMl ? 'en-US-AndrewMultilingualNeural' : 'ml-IN-MidhunNeural'
            setSelectedVoice(next)
            sendWsMessage('set_voice', { voice: next })
          }}
          title={isMl ? 'Voice: Malayalam — switch to English' : 'Voice: English — switch to Malayalam'}
          className="mb-1 h-8 shrink-0 cursor-pointer rounded-full border border-white/10 px-3 text-[12px] text-white/70 transition-colors hover:border-white/30 hover:text-white"
        >
          {isMl ? 'മലയാളം' : 'English'}
        </button>

        <RoundButton title="Voice settings" active={voiceSettingsOpen} onClick={() => setVoiceSettingsOpen(true)}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
            <line x1="4" y1="21" x2="4" y2="14" /><line x1="4" y1="10" x2="4" y2="3" />
            <line x1="12" y1="21" x2="12" y2="12" /><line x1="12" y1="8" x2="12" y2="3" />
            <line x1="20" y1="21" x2="20" y2="16" /><line x1="20" y1="12" x2="20" y2="3" />
            <line x1="1" y1="14" x2="7" y2="14" /><line x1="9" y1="8" x2="15" y2="8" /><line x1="17" y1="16" x2="23" y2="16" />
          </svg>
        </RoundButton>

        <RoundButton title="Send" active={!!input.trim()} onClick={() => { void submit(); audioEngine.playSuccess() }}>
          <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round">
            <line x1="12" y1="19" x2="12" y2="5" /><polyline points="5 12 12 5 19 12" />
          </svg>
        </RoundButton>
      </div>

      <AnimatePresence>
        {voiceSettingsOpen && (
          <Suspense fallback={null}>
            <VoiceSettings onClose={() => setVoiceSettingsOpen(false)} />
          </Suspense>
        )}
      </AnimatePresence>
    </div>
  )
}
