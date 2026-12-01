import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, test, vi } from 'vitest'
import App from './App'
import type { Change, Snapshot } from './api'

vi.mock('./MapPanel', () => ({ MapPanel: () => <div>Map test double</div> }))

const sample: Snapshot = {
  seq: 1,
  server_time_ms: Date.now(),
  config: {
    trail_window_minutes: 60,
    max_text_chars: 48,
    comms_loss_moving_s: 35,
    comms_loss_still_s: 200,
  },
  devices: [{ dev_id: 1, label: 'Tracker 1', enabled: true }],
  trackers: [
    {
      dev_id: 1,
      battery_v: 3.2,
      last_seen_at_ms: Date.now() - 36000,
      fix: null,
      flags: { low_battery: true },
      moving: true,
      comms_lost: false,
    },
  ],
  trails: {},
  alerts: { active: [], recent: [] },
  geofences: [],
  messages: [],
  gateway: { connected: true, radio_profile: 'FL1' },
  services: { api: true },
}

class Socket {
  static instances: Socket[] = []
  onopen: (() => void) | null = null
  onclose: ((value: { code: number }) => void) | null = null
  onmessage: ((value: { data: string }) => void) | null = null
  send = vi.fn()
  close = vi.fn()
  constructor() {
    Socket.instances.push(this)
  }
  message(value: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(value) }))
  }
}

const json = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status })

afterEach(() => {
  vi.unstubAllGlobals()
  Socket.instances = []
})

test('loads, applies sequential changes, ignores duplicates, resynchronizes gaps and reconnects', async () => {
  const fetch = vi.fn().mockImplementation(() => Promise.resolve(json(sample)))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('WebSocket', Socket)
  render(<App />)
  await screen.findByText('No fix')
  expect(screen.getByText('3.20 V · Low')).toBeInTheDocument()
  expect(screen.getByText('Stale')).toBeInTheDocument()
  const first = Socket.instances[0]!
  act(() => first.onopen?.())
  expect(first.send).toHaveBeenCalledWith(JSON.stringify({ type: 'subscribe', after_seq: 1 }))
  const change: Change = {
    type: 'change',
    seq: 2,
    entity: 'tracker',
    key: '1',
    op: 'upsert',
    data: { ...sample.trackers[0], comms_lost: true },
  }
  first.message(change)
  expect(screen.getByText('Communications lost')).toBeInTheDocument()
  first.message({ ...change, data: { ...sample.trackers[0], comms_lost: false } })
  expect(screen.getByText('Communications lost')).toBeInTheDocument()
  first.message({ ...change, seq: 4 })
  await waitFor(() => expect(Socket.instances.length).toBe(2))
  expect(fetch).toHaveBeenCalledTimes(2)
  act(() => Socket.instances[1]!.onclose?.({ code: 1006 }))
  await waitFor(() => expect(Socket.instances.length).toBe(3), { timeout: 3000 })
  expect(fetch).toHaveBeenCalledTimes(3)
})

test('shows each alert once and keeps active alerts ahead of cleared history', async () => {
  const kinds = ['sos', 'man_down', 'comms_loss', 'geofence_enter', 'geofence_exit']
  const recent = kinds.map((kind, index) => ({
    alert_id: index + 1,
    kind,
    dev_id: 1,
    raised_at_ms: index,
    cleared_at_ms: index === 0 ? null : index,
  }))
  vi.stubGlobal('fetch', () =>
    Promise.resolve(json({ ...sample, alerts: { active: [recent[0]], recent } })),
  )
  vi.stubGlobal('WebSocket', Socket)
  render(<App />)
  await screen.findByText('SOS')
  const panel = screen.getByRole('heading', { name: 'Alerts' }).parentElement!
  const rows = within(panel).getAllByRole('listitem')
  expect(rows.map((row) => row.querySelector('strong')?.textContent)).toEqual([
    'SOS',
    'Exited geofence',
    'Entered geofence',
    'Communications lost',
    'Man-down',
  ])
})

test('validates ASCII, preserves rejected drafts, and displays confirmed delivery transitions', async () => {
  let sends = 0
  const fetch = vi.fn((_url: string, init?: RequestInit) => {
    if (init?.method === 'POST') {
      sends++
      return Promise.resolve(
        sends === 1 ? json({ detail: 'Outbox unavailable' }, 503) : json({ seq: 2 }, 201),
      )
    }
    return Promise.resolve(json(sample))
  })
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('WebSocket', Socket)
  render(<App />)
  const input = await screen.findByLabelText('Message', { selector: 'textarea' })
  const button = screen.getByRole('button', { name: 'Send message' })
  fireEvent.click(screen.getByRole('checkbox', { name: 'Tracker 1' }))
  fireEvent.change(input, { target: { value: 'café' } })
  expect(button).toBeDisabled()
  fireEvent.change(input, { target: { value: 'x'.repeat(60) } })
  expect(input).toHaveValue('x'.repeat(48))
  fireEvent.change(input, { target: { value: 'We\u2019re here' } })
  expect(input).toHaveValue("We're here")
  fireEvent.click(button)
  await screen.findByText('Outbox unavailable')
  expect(input).toHaveValue("We're here")
  fireEvent.click(button)
  await screen.findByRole('button', { name: 'Confirming…' })
  const bodies = fetch.mock.calls
    .filter(([, init]) => init?.method === 'POST')
    .map(([, init]) => JSON.parse(String(init?.body)))
  expect(bodies[0]).toEqual(bodies[1])
  expect(screen.queryByText("We're here", { selector: 'strong' })).not.toBeInTheDocument()
  const socket = Socket.instances[0]!
  const statuses = ['pending', 'sent', 'acknowledged', 'unconfirmed']
  for (const [index, status] of statuses.entries()) {
    socket.message({
      type: 'change',
      seq: 2 + index,
      entity: 'message',
      key: '1',
      op: 'upsert',
      data: {
        message_id: 1,
        text: "We're here",
        deliveries: [{ delivery_id: 1, dev_id: 1, status, attempts: index }],
      },
    })
    await screen.findByText(new RegExp(status, 'i'))
  }
  expect(input).toHaveValue('')
})
