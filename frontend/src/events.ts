import { ref } from 'vue'
import { token } from './api'

export type ServerEventTopic = 'connected' | 'trace.finished' | 'job.updated' | 'index.scip_imported' | string

type Listener = (topic: ServerEventTopic, data: Record<string, any>) => void

const listeners = new Set<Listener>()
export const sseConnected = ref(false)

let abortController: AbortController | null = null
let reconnectTimer: ReturnType<typeof setTimeout> | undefined
let attempt = 0
let started = false

function notify(topic: ServerEventTopic, data: Record<string, any>) {
  for (const fn of listeners) {
    try {
      fn(topic, data)
    } catch {
      // Listener errors must never break the stream.
    }
  }
}

function scheduleReconnect() {
  if (!started) return
  clearTimeout(reconnectTimer)
  const delay = Math.min(30000, 1000 * 2 ** Math.min(attempt, 5))
  attempt++
  reconnectTimer = setTimeout(() => {
    void connect()
  }, delay)
}

function parseChunk(raw: string) {
  let topic = 'message'
  const dataLines: string[] = []
  for (const line of raw.split('\n')) {
    if (!line || line.startsWith(':')) continue
    if (line.startsWith('event:')) topic = line.slice(6).trim()
    else if (line.startsWith('data:')) dataLines.push(line.slice(5).trim())
  }
  if (!dataLines.length) return
  let parsed: Record<string, any> = {}
  try {
    parsed = JSON.parse(dataLines.join('\n'))
  } catch {
    return
  }
  notify(topic, parsed)
}

async function connect() {
  if (!started || typeof fetch !== 'function') return
  abortController?.abort()
  abortController = new AbortController()
  const headers: Record<string, string> = { Accept: 'text/event-stream' }
  if (token.value) headers.Authorization = `Bearer ${token.value}`
  try {
    const response = await fetch('/api/v1/events', { headers, signal: abortController.signal })
    if (response.status === 401 || response.status === 403) {
      sseConnected.value = false
      started = false
      return
    }
    if (!response.ok || !response.body) {
      sseConnected.value = false
      scheduleReconnect()
      return
    }
    sseConnected.value = true
    attempt = 0
    const reader = response.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''
    while (started) {
      const { value, done } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })
      const blocks = buffer.split('\n\n')
      buffer = blocks.pop() || ''
      for (const block of blocks) parseChunk(block)
    }
  } catch {
    // Disconnected or aborted.
  } finally {
    sseConnected.value = false
    if (started && !abortController?.signal.aborted) scheduleReconnect()
  }
}

export function startEventStream() {
  if (started || typeof window === 'undefined') return
  started = true
  void connect()
}

export function stopEventStream() {
  started = false
  clearTimeout(reconnectTimer)
  abortController?.abort()
  abortController = null
  sseConnected.value = false
}

export function onServerEvent(listener: Listener): () => void {
  listeners.add(listener)
  return () => {
    listeners.delete(listener)
  }
}
