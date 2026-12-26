import { useCallback, useEffect, useRef, useState } from 'react'
import { useJarvisStore } from '@/stores/jarvis.store'

/**
 * Malayalam typing: write Manglish, get മലയാളം.
 *
 * Each word is converted when it is finished (space, punctuation or Enter). The last word's other
 * spellings are offered as `suggestions`; picking one swaps it in place.
 */

const TIMEOUT_MS = 3500
const STORAGE_KEY = 'astryx-malayalam-typing'

export interface Suggestions {
  /** The spelling now in the text */
  current: string
  options: string[]
}

export function useMalayalamTyping(text: string, setText: (update: (prev: string) => string) => void) {
  const ws = useJarvisStore((s) => s.ws)
  const [enabled, setEnabled] = useState(() => {
    try { return localStorage.getItem(STORAGE_KEY) === '1' } catch { return false }
  })
  const [suggestions, setSuggestions] = useState<Suggestions | null>(null)
  const waiting = useRef(new Map<string, (words: string[]) => void>())

  useEffect(() => {
    if (!ws) return
    const onMessage = (event: MessageEvent): void => {
      try {
        const msg = JSON.parse(event.data)
        if (msg.type !== 'transliterated') return
        waiting.current.get(msg.payload.requestId)?.(msg.payload.words ?? [])
      } catch { /* not for us */ }
    }
    ws.addEventListener('message', onMessage)
    return () => ws.removeEventListener('message', onMessage)
  }, [ws])

  const convert = useCallback((word: string): Promise<string[]> => new Promise((resolve) => {
    if (!ws || ws.readyState !== WebSocket.OPEN) { resolve([]); return }
    const requestId = crypto.randomUUID()
    const finish = (words: string[]): void => {
      clearTimeout(timer)
      waiting.current.delete(requestId)
      resolve(words)
    }
    const timer = setTimeout(() => finish([]), TIMEOUT_MS)
    waiting.current.set(requestId, finish)
    ws.send(JSON.stringify({ type: 'transliterate', payload: { word, requestId } }))
  }), [ws])

  /** Call after each edit with the new text and caret: converts the word just finished before the caret. */
  const onTyped = useCallback((value: string, caret: number): void => {
    if (!enabled) return
    const m = /([A-Za-z]+)([\s.,!?;:])$/.exec(value.slice(0, caret))
    if (!m) return
    const [, word, end] = m
    const start = caret - word.length - 1
    void convert(word).then((options) => {
      if (!options.length) return
      setText((prev) => {
        // The user kept typing while we waited; the word is normally still where it was
        const at = prev.startsWith(word + end, start) ? start : prev.lastIndexOf(word + end)
        return at < 0 ? prev : prev.slice(0, at) + options[0] + prev.slice(at + word.length)
      })
      setSuggestions({ current: options[0], options: [...options, word] })
    })
  }, [enabled, convert, setText])

  const pick = useCallback((option: string): void => {
    if (!suggestions) return
    setText((prev) => {
      const at = prev.lastIndexOf(suggestions.current)
      return at < 0 ? prev : prev.slice(0, at) + option + prev.slice(at + suggestions.current.length)
    })
    setSuggestions({ ...suggestions, current: option })
  }, [suggestions, setText])

  /** The text to send: also converts a last word that has no space after it yet. */
  const finalize = useCallback(async (value: string): Promise<string> => {
    const m = enabled ? /([A-Za-z]+)$/.exec(value) : null
    if (!m) return value
    const [best] = await convert(m[1])
    return best ? value.slice(0, m.index) + best : value
  }, [enabled, convert])

  const toggle = useCallback((): void => {
    setEnabled((on) => {
      try { localStorage.setItem(STORAGE_KEY, on ? '0' : '1') } catch { /* private mode */ }
      return !on
    })
    setSuggestions(null)
  }, [])

  return { enabled, toggle, suggestions: enabled && text ? suggestions : null, onTyped, pick, finalize }
}
