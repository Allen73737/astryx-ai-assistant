import { useEffect, useRef, useCallback } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'
import { useVoiceStore } from '@/stores/voice.store'

/**
 * useVoiceCapture — Browser-side microphone capture for ASTRYX.
 *
 * - Captures at the device rate, resamples to 16 kHz for Whisper
 * - Adaptive voice-activity detection: the noise floor is learned only from
 *   non-speech frames, and speech must rise clearly above it (room hum, fans
 *   and AGC noise no longer count as "talking")
 * - Utterance segmentation with pre-roll: audio is sent once per spoken
 *   phrase, ~0.75 s after you stop talking — in both wake-word and
 *   conversation mode (no fixed 3 s chunks, far fewer STT calls)
 * - Conversation idle timeout that resets whenever you speak and is paused
 *   while ASTRYX is thinking or talking
 * - Hard mute during TTS + short post-speech cooldown (no self-hearing)
 * - Live waveform data broadcast to voice.store for visualization
 */

const TARGET_SAMPLE_RATE = 16000
const CAPTURE_SAMPLE_RATE = 48000
const FRAME_SIZE = 2048                 // ~43 ms at 48 kHz
// Double-clap wake: two sharp transients 120–800 ms apart. A clap is a sudden spike (onset well
// above the previous frame), far above the room noise, with a high crest factor — speech is smoother.
const CLAP_MIN_PEAK = 0.18              // absolute floor (browser noise suppression flattens claps)
const CLAP_NOISE_RATIO = 25             // peak must be this far above the learned noise floor
const CLAP_CREST = 5.5                  // peak / rms of the frame
const CLAP_ONSET_RATIO = 3.0            // peak vs the previous frame's peak (sudden, not a rising voice)
const DOUBLE_CLAP_MIN_GAP_MS = 120
const DOUBLE_CLAP_MAX_GAP_MS = 800
const DOUBLE_CLAP_COOLDOWN_MS = 2500
const MUTE_COOLDOWN_MS = 400

// Voice activity detection — relative to the learned room noise. The absolute floor is
// deliberately low: some laptop array mics (Intel SST) deliver speech at RMS ≈ 0.001–0.01.
const MIN_SPEECH_RMS = 0.0008           // absolute floor for "voiced"
const NOISE_MULTIPLIER = 3.0            // ≈ +10 dB above the learned noise floor
const STATS_INTERVAL_MS = 5000          // mic level report to the backend log
const SPEECH_START_FRAMES = 2           // consecutive voiced frames to open an utterance
const PRE_ROLL_FRAMES = 8               // ~340 ms kept from before speech onset
const MIN_SPEECH_MS = 250               // ignore clicks / coughs shorter than this
const END_SILENCE_MS = { conversation: 750, wake: 600 }
const MAX_UTTERANCE_MS = { conversation: 15000, wake: 6000 }
const CONVERSATION_IDLE_MS = 20000

// Talking over Astryx: its own voice reaches the mic too, so you have to be clearly louder than that echo.
// The backend then checks the words (core/voice_engine.py is_echo) before it stops talking.
const BARGE_ECHO_RATIO = 2.2
const BARGE_SETTLE_MS = 700             // learn the echo level first
const BARGE_START_FRAMES = 5            // ~210 ms of continuous loud speech
const BARGE_END_SILENCE_MS = 500
const BARGE_MAX_MS = 6000
const BARGE_GAP_MS = 1500               // between two attempts

let globalAudioContext: AudioContext | null = null

export function resumeAudioContext(): void {
  if (globalAudioContext && globalAudioContext.state === 'suspended') {
    globalAudioContext.resume().then(() => {
      console.log('[Voice] AudioContext manually resumed')
    }).catch(err => {
      console.error('[Voice] Failed to resume AudioContext:', err)
    })
  }
}

function floatTo16BitPCMBase64(samples: Float32Array): string {
  const int16 = new Int16Array(samples.length)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    int16[i] = s < 0 ? s * 0x8000 : s * 0x7fff
  }
  const bytes = new Uint8Array(int16.buffer)
  let binary = ''
  const chunkSize = 0x8000
  for (let i = 0; i < bytes.length; i += chunkSize) {
    binary += String.fromCharCode.apply(null, Array.from(bytes.subarray(i, i + chunkSize)))
  }
  return btoa(binary)
}

function concatFloat32(buffers: Float32Array[]): Float32Array {
  const result = new Float32Array(buffers.reduce((sum, buf) => sum + buf.length, 0))
  let offset = 0
  for (const buf of buffers) {
    result.set(buf, offset)
    offset += buf.length
  }
  return result
}

/** Resample to 16 kHz. Each output sample averages the input it covers: plain interpolation folds
 *  everything above 8 kHz (the hiss of s, sh, ch) back into the speech band as noise. */
function resampleTo16k(samples: Float32Array, fromRate: number): Float32Array {
  if (!fromRate || fromRate === TARGET_SAMPLE_RATE) return samples
  const ratio = fromRate / TARGET_SAMPLE_RATE
  const result = new Float32Array(Math.floor(samples.length / ratio))
  for (let i = 0; i < result.length; i++) {
    const start = Math.floor(i * ratio)
    const end = Math.max(start + 1, Math.min(samples.length, Math.floor((i + 1) * ratio)))
    let sum = 0
    for (let j = start; j < end; j++) sum += samples[j]
    result[i] = sum / (end - start)
  }
  return result
}

// ── Dictation: speak, and the text is typed into whichever app has the cursor ──
const DICTATION_MAX_MS = 180000
const dictation = {
  active: false,
  frames: [] as Float32Array[],
  timer: null as ReturnType<typeof setTimeout> | null
}

function flushDictation(): void {
  if (!dictation.frames.length) return
  const rate = globalAudioContext?.sampleRate || CAPTURE_SAMPLE_RATE
  const audio = floatTo16BitPCMBase64(resampleTo16k(concatFloat32(dictation.frames), rate))
  dictation.frames = []
  useJarvisStore.getState().sendWsMessage('dictation_chunk', { audio })
}

export function startDictation(): void {
  if (dictation.active || useJarvisStore.getState().connectionStatus !== 'connected') return
  resumeAudioContext()
  dictation.active = true
  dictation.frames = []
  dictation.timer = setTimeout(stopDictation, DICTATION_MAX_MS)
  useJarvisStore.getState().sendWsMessage('dictation_start', {})
}

export function stopDictation(): void {
  if (!dictation.active) return
  dictation.active = false
  if (dictation.timer) clearTimeout(dictation.timer)
  flushDictation()
  useJarvisStore.getState().sendWsMessage('dictation_stop', {})
}

export function toggleDictation(): void {
  if (dictation.active) stopDictation()
  else startDictation()
}

export function useVoiceCapture(): void {
  const ws = useJarvisStore((s) => s.ws)
  const isListening = useRef(false)
  const isConversation = useRef(false)
  const ttsActive = useRef(false)
  const mediaStreamRef = useRef<MediaStream | null>(null)
  const audioContextRef = useRef<AudioContext | null>(null)
  const processorRef = useRef<ScriptProcessorNode | null>(null)
  const idleTimer = useRef<ReturnType<typeof setTimeout> | null>(null)
  const muteUntil = useRef(0)
  const firstClapAt = useRef(0)
  const lastDoubleClapAt = useRef(0)
  const prevFramePeak = useRef(0)

  // Utterance segmentation state
  const noiseFloor = useRef(0.001)
  const preRoll = useRef<Float32Array[]>([])
  const utterance = useRef<Float32Array[]>([])
  const inUtterance = useRef(false)
  const voicedRun = useRef(0)
  const utteranceStart = useRef(0)
  const lastVoiced = useRef(0)
  const speechMs = useRef(0)

  const barge = useRef({ since: 0, echo: 0, run: 0, frames: [] as Float32Array[], active: false, startedAt: 0, voicedAt: 0, sentAt: 0 })

  const lastWaveformUpdate = useRef(0)
  const stats = useRef({ since: Date.now(), rms: 0, peak: 0, voicedFrames: 0, utterances: 0, mutedFrames: 0 })

  const sendWsMessage = useCallback(
    (type: string, payload: Record<string, unknown>) => {
      if (ws && ws.readyState === WebSocket.OPEN) {
        ws.send(JSON.stringify({ type, payload }))
      }
    },
    [ws]
  )

  const updateWaveform = useCallback((samples: Float32Array) => {
    const now = Date.now()
    if (now - lastWaveformUpdate.current < 50) return // Max 20fps updates
    lastWaveformUpdate.current = now

    const step = Math.max(1, Math.floor(samples.length / 48))
    const newWaveform: number[] = []
    for (let i = 0; i < 48; i++) {
      const idx = i * step
      let peak = 0
      for (let j = 0; j < step && idx + j < samples.length; j++) {
        const abs = Math.abs(samples[idx + j])
        if (abs > peak) peak = abs
      }
      newWaveform.push(peak * 100)
    }
    useVoiceStore.getState().setWaveformData(newWaveform)
  }, [])

  const resetUtterance = useCallback(() => {
    inUtterance.current = false
    utterance.current = []
    preRoll.current = []
    voicedRun.current = 0
    speechMs.current = 0
  }, [])

  const clearIdleTimer = useCallback(() => {
    if (idleTimer.current) {
      clearTimeout(idleTimer.current)
      idleTimer.current = null
    }
  }, [])

  // Conversation ends only after real idleness (no speech, not thinking, not talking)
  const armIdleTimer = useCallback(() => {
    clearIdleTimer()
    if (!isConversation.current) return
    idleTimer.current = setTimeout(() => {
      if (isConversation.current && !inUtterance.current && !ttsActive.current) {
        sendWsMessage('silence_timeout', {})
      }
    }, CONVERSATION_IDLE_MS)
  }, [clearIdleTimer, sendWsMessage])

  const finishUtterance = useCallback(() => {
    const frames = utterance.current
    const spoke = speechMs.current
    resetUtterance()
    if (spoke < MIN_SPEECH_MS || frames.length === 0) return
    stats.current.utterances++

    const currentRate = audioContextRef.current?.sampleRate || CAPTURE_SAMPLE_RATE
    const b64 = floatTo16BitPCMBase64(resampleTo16k(concatFloat32(frames), currentRate))
    sendWsMessage(isConversation.current ? 'voice_command' : 'audio_chunk', {
      audio: b64,
      sampleRate: TARGET_SAMPLE_RATE
    })
  }, [resetUtterance, sendWsMessage])

  /** Mic frames while Astryx is thinking or talking: only speech that stands out from its own voice is sent on. */
  const listenOver = useCallback((frame: Float32Array) => {
    const b = barge.current
    const now = Date.now()
    if (!b.since) Object.assign(b, { since: now, echo: 0, run: 0, frames: [], active: false })
    let mean = 0
    for (let i = 0; i < frame.length; i++) mean += frame[i]
    mean /= frame.length
    let sum = 0
    for (let i = 0; i < frame.length; i++) sum += (frame[i] - mean) ** 2
    const rms = Math.sqrt(sum / frame.length)
    const loud = rms > Math.max(b.echo * BARGE_ECHO_RATIO, noiseFloor.current * NOISE_MULTIPLIER, MIN_SPEECH_RMS * 2)
    if (!loud || now - b.since < BARGE_SETTLE_MS) {
      // Follow the echo's peaks quickly and let them fade slowly
      b.echo = rms > b.echo ? b.echo + (rms - b.echo) * 0.5 : b.echo * 0.98
    }
    if (now - b.since < BARGE_SETTLE_MS || now - b.sentAt < BARGE_GAP_MS) return

    b.frames.push(frame)
    if (!b.active) {
      if (b.frames.length > PRE_ROLL_FRAMES + BARGE_START_FRAMES) b.frames.shift()
      b.run = loud ? b.run + 1 : 0
      if (b.run >= BARGE_START_FRAMES) Object.assign(b, { active: true, startedAt: now, voicedAt: now })
      return
    }
    if (loud) b.voicedAt = now
    if (now - b.voicedAt < BARGE_END_SILENCE_MS && now - b.startedAt < BARGE_MAX_MS) return
    const rate = audioContextRef.current?.sampleRate || CAPTURE_SAMPLE_RATE
    sendWsMessage('barge_in', { audio: floatTo16BitPCMBase64(resampleTo16k(concatFloat32(b.frames), rate)), sampleRate: TARGET_SAMPLE_RATE })
    Object.assign(b, { active: false, run: 0, frames: [], sentAt: now })
  }, [sendWsMessage])

  const startCapture = useCallback(async () => {
    if (isListening.current) return
    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          sampleRate: CAPTURE_SAMPLE_RATE,
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        }
      })

      mediaStreamRef.current = stream
      const audioContext = new AudioContext({ sampleRate: CAPTURE_SAMPLE_RATE })
      audioContextRef.current = audioContext
      globalAudioContext = audioContext

      if (audioContext.state === 'suspended') {
        const resumeAudio = () => {
          audioContext.resume().then(() => {
            console.log('[Voice] AudioContext resumed successfully')
          })
          window.removeEventListener('click', resumeAudio)
          window.removeEventListener('keydown', resumeAudio)
        }
        window.addEventListener('click', resumeAudio)
        window.addEventListener('keydown', resumeAudio)
      }

      const source = audioContext.createMediaStreamSource(stream)
      const processor = audioContext.createScriptProcessor(FRAME_SIZE, 1, 1)
      processorRef.current = processor

      processor.onaudioprocess = (event: AudioProcessingEvent) => {
        // Zero output buffer to guarantee no speaker leakage in Web Audio graph
        for (let ch = 0; ch < event.outputBuffer.numberOfChannels; ch++) {
          event.outputBuffer.getChannelData(ch).fill(0)
        }

        // ═══ DICTATION: everything goes to the text, nothing to the assistant ═══
        if (dictation.active) {
          if (inUtterance.current || preRoll.current.length) resetUtterance()
          const frame = new Float32Array(event.inputBuffer.getChannelData(0))
          updateWaveform(frame)
          dictation.frames.push(frame)
          if (dictation.frames.length * FRAME_SIZE >= CAPTURE_SAMPLE_RATE) flushDictation()   // about once a second
          return
        }

        // ═══ While ASTRYX thinks/talks (plus a short echo cooldown) normal listening is off; only listenOver hears ═══
        const orbState = useJarvisStore.getState().orbState
        if (ttsActive.current || orbState === 'speaking' || orbState === 'processing' ||
            orbState === 'model_swap' || Date.now() < muteUntil.current) {
          if (inUtterance.current || preRoll.current.length) resetUtterance()
          stats.current.mutedFrames++
          if (Date.now() >= muteUntil.current && orbState !== 'model_swap') {
            listenOver(new Float32Array(event.inputBuffer.getChannelData(0)))
          }
          if (Date.now() - stats.current.since >= STATS_INTERVAL_MS) {
            sendWsMessage('mic_stats', {
              muted: stats.current.mutedFrames,
              mode: 'muted:' + (ttsActive.current ? 'tts' : orbState)
            })
            stats.current = { since: Date.now(), rms: 0, peak: 0, voicedFrames: 0, utterances: 0, mutedFrames: 0 }
          }
          return
        }
        barge.current.since = 0

        const samples = new Float32Array(event.inputBuffer.getChannelData(0))

        // Remove DC offset and measure
        let sum = 0
        for (let i = 0; i < samples.length; i++) sum += samples[i]
        const mean = sum / samples.length
        let peak = 0
        let sumSq = 0
        for (let i = 0; i < samples.length; i++) {
          samples[i] -= mean
          const abs = Math.abs(samples[i])
          sumSq += samples[i] * samples[i]
          if (abs > peak) peak = abs
        }
        const rms = Math.sqrt(sumSq / samples.length)

        updateWaveform(samples)
        useVoiceStore.getState().setVolume(Math.min(1, rms * 50))

        const now = Date.now()

        // ═══ DOUBLE-CLAP DETECTION (idle mode only) ═══
        const isClap = peak > Math.max(CLAP_MIN_PEAK, noiseFloor.current * CLAP_NOISE_RATIO) &&
          peak / (rms + 0.0001) > CLAP_CREST &&
          peak > prevFramePeak.current * CLAP_ONSET_RATIO
        prevFramePeak.current = peak
        if (isClap && !isConversation.current && now - lastDoubleClapAt.current > DOUBLE_CLAP_COOLDOWN_MS) {
          const gap = now - firstClapAt.current
          if (gap >= DOUBLE_CLAP_MIN_GAP_MS && gap <= DOUBLE_CLAP_MAX_GAP_MS) {
            firstClapAt.current = 0
            lastDoubleClapAt.current = now
            resetUtterance()        // the claps' echo must not be sent as speech
            sendWsMessage('clap_detected', { claps: 2 })
          } else if (gap > DOUBLE_CLAP_MIN_GAP_MS) {
            firstClapAt.current = now   // first clap — wait for the second
          }
          return
        }

        // ═══ ADAPTIVE VAD ═══
        const voiced = rms > Math.max(noiseFloor.current * NOISE_MULTIPLIER, MIN_SPEECH_RMS)
        if (!voiced) {
          // Learn the noise floor from non-speech only: drop fast, rise slowly
          const rate = rms < noiseFloor.current ? 0.2 : 0.02
          noiseFloor.current = Math.min(0.03, Math.max(0.0001, noiseFloor.current + (rms - noiseFloor.current) * rate))
        }

        // Level telemetry (max RMS/peak over the interval) for the backend log
        const st = stats.current
        st.rms = Math.max(st.rms, rms)
        st.peak = Math.max(st.peak, peak)
        if (voiced) st.voicedFrames++
        if (now - st.since >= STATS_INTERVAL_MS) {
          sendWsMessage('mic_stats', {
            rms: +st.rms.toFixed(5), peak: +st.peak.toFixed(4),
            noiseFloor: +noiseFloor.current.toFixed(5),
            threshold: +Math.max(noiseFloor.current * NOISE_MULTIPLIER, MIN_SPEECH_RMS).toFixed(5),
            voicedFrames: st.voicedFrames, utterances: st.utterances, muted: st.mutedFrames,
            mode: isConversation.current ? 'conversation' : 'wake'
          })
          stats.current = { since: now, rms: 0, peak: 0, voicedFrames: 0, utterances: 0, mutedFrames: 0 }
        }

        const sampleRate = audioContextRef.current?.sampleRate || CAPTURE_SAMPLE_RATE
        const frameMs = (samples.length / sampleRate) * 1000
        const mode = isConversation.current ? 'conversation' : 'wake'

        if (!inUtterance.current) {
          preRoll.current.push(samples)
          if (preRoll.current.length > PRE_ROLL_FRAMES) preRoll.current.shift()
          voicedRun.current = voiced ? voicedRun.current + 1 : 0
          if (voicedRun.current >= SPEECH_START_FRAMES) {
            inUtterance.current = true
            utterance.current = preRoll.current
            preRoll.current = []
            utteranceStart.current = now
            lastVoiced.current = now
            speechMs.current = voicedRun.current * frameMs
            clearIdleTimer()
          }
          return
        }

        utterance.current.push(samples)
        if (voiced) {
          lastVoiced.current = now
          speechMs.current += frameMs
        }
        if (now - lastVoiced.current >= END_SILENCE_MS[mode] ||
            now - utteranceStart.current >= MAX_UTTERANCE_MS[mode]) {
          finishUtterance()
          armIdleTimer()
        }
      }

      source.connect(processor)
      // Route through a silent gain node so the graph runs without any speaker output
      const silentGain = audioContext.createGain()
      silentGain.gain.value = 0
      processor.connect(silentGain)
      silentGain.connect(audioContext.destination)

      isListening.current = true
      console.log('[Voice] Mic capture started (adaptive VAD, utterance segmentation, 16 kHz)')
    } catch (err) {
      console.error('[Voice] Failed to start mic capture:', err)
      sendWsMessage('mic_error', { error: String(err) })
    }
  }, [sendWsMessage, resetUtterance, updateWaveform, clearIdleTimer, finishUtterance, armIdleTimer, listenOver])

  const stopCapture = useCallback(() => {
    isListening.current = false
    isConversation.current = false
    clearIdleTimer()

    processorRef.current?.disconnect()
    audioContextRef.current?.close()
    mediaStreamRef.current?.getTracks().forEach((t) => t.stop())

    processorRef.current = null
    audioContextRef.current = null
    mediaStreamRef.current = null
  }, [clearIdleTimer])

  // Listen for backend events
  useEffect(() => {
    if (!ws) return

    const handleWsMessage = (event: MessageEvent) => {
      try {
        const msg = JSON.parse(event.data)

        switch (msg.type) {
          case 'start_listening':
            startCapture()
            break
          case 'stop_listening':
            stopCapture()
            break
          case 'conversation_started':
            isConversation.current = true
            resetUtterance()
            useJarvisStore.getState().setOrbState('listening')
            armIdleTimer()
            break
          case 'conversation_ended':
            isConversation.current = false
            resetUtterance()
            clearIdleTimer()
            useJarvisStore.getState().setOrbState('standby')
            break
          case 'tts_start':
            ttsActive.current = true
            resetUtterance()
            clearIdleTimer()
            break
          case 'tts_playback_complete':
            ttsActive.current = false
            muteUntil.current = Date.now() + MUTE_COOLDOWN_MS
            resetUtterance()
            armIdleTimer()
            break
        }
      } catch {
        // ignore
      }
    }

    ws.addEventListener('message', handleWsMessage)
    startCapture()

    return () => {
      ws.removeEventListener('message', handleWsMessage)
    }
  }, [ws, startCapture, stopCapture, resetUtterance, armIdleTimer, clearIdleTimer])

  useEffect(() => {
    return () => stopCapture()
  }, [stopCapture])
}
