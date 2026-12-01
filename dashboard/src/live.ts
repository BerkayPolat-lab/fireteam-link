import { useEffect, useState } from 'react'
import { ApiError, applyChange, request } from './api'
import type { LiveFrame, Snapshot } from './api'

type Status = 'loading' | 'live' | 'reconnecting' | 'sign-in' | 'replaced'

export function useLive(run: number) {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null)
  const [status, setStatus] = useState<Status>('loading')
  const [clockOffset, setClockOffset] = useState(0)
  useEffect(() => {
    const abort = new AbortController()
    let socket: WebSocket | undefined
    let timer: number | undefined
    let deadline: number | undefined
    let backoff = 500
    // A login or logout starts a new external session and invalidates the prior view.
    // oxlint-disable-next-line react/set-state-in-effect
    setSnapshot(null)
    setStatus('loading')
    const stopped = () => abort.signal.aborted
    const disconnect = () => {
      window.clearTimeout(deadline)
      if (socket) {
        socket.onclose = null
        socket.close()
        socket = undefined
      }
    }
    const retry = (delay = backoff) => {
      disconnect()
      if (stopped()) return
      setStatus('reconnecting')
      backoff = Math.min(backoff * 2, 5000)
      window.clearTimeout(timer)
      timer = window.setTimeout(() => void load(), delay)
    }
    const clock = (time: number) => setClockOffset(time - Date.now())
    async function load() {
      try {
        let current = await request<Snapshot>('/snapshot', 'GET', undefined, abort.signal)
        if (stopped()) return
        setSnapshot(current)
        clock(current.server_time_ms)
        const scheme = window.location.protocol === 'https:' ? 'wss:' : 'ws:'
        socket = new WebSocket(`${scheme}//${window.location.host}/api/v1/live`)
        const connection = socket
        const watch = () => {
          window.clearTimeout(deadline)
          deadline = window.setTimeout(retry, 25_000)
        }
        watch()
        let stalled = 0
        connection.onopen = () =>
          connection.send(JSON.stringify({ type: 'subscribe', after_seq: current.seq }))
        connection.onmessage = (event: MessageEvent<string>) => {
          if (stopped() || socket !== connection) return
          watch()
          try {
            const frame = JSON.parse(event.data) as LiveFrame
            if (frame.type === 'resync') {
              retry(0)
              return
            }
            if (frame.type === 'change') {
              const next = applyChange(current, frame)
              if (!next) {
                retry(0)
                return
              }
              current = next
            } else if (frame.type === 'heartbeat') {
              clock(frame.server_time_ms)
              stalled = frame.seq > current.seq ? stalled + 1 : 0
              if (stalled >= 2) {
                retry(0)
                return
              }
            } else if (frame.type === 'health') {
              current = { ...current, services: frame.services, gateway: frame.gateway }
            }
            backoff = 500
            setSnapshot(current)
            setStatus('live')
          } catch {
            retry(0)
          }
        }
        connection.onclose = (event) => {
          if (stopped()) return
          if (event.code === 4401 || event.code === 4409) {
            disconnect()
            setSnapshot(null)
            setStatus(event.code === 4401 ? 'sign-in' : 'replaced')
          } else retry()
        }
      } catch (error) {
        if (stopped()) return
        if (error instanceof ApiError && error.status === 401) {
          setSnapshot(null)
          setStatus('sign-in')
        } else retry()
      }
    }
    void load()
    return () => {
      abort.abort()
      window.clearTimeout(timer)
      disconnect()
    }
  }, [run])
  return { snapshot, status, clockOffset }
}
