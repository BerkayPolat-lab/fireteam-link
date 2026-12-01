export type Device = { dev_id: number; label: string; enabled: boolean }
export type Fix = {
  valid: boolean
  fix_time: number
  lat: number
  lon: number
  speed_mps: number
  hdop: number | null
  sats: number
}
export type Tracker = {
  dev_id: number
  last_seen_at_ms: number | null
  fix: Fix | null
  battery_v: number | null
  moving: boolean
  flags: Record<string, boolean>
  comms_lost: boolean
}
export type Point = [number, number, number]
export type Coordinate = [number, number]
export type FenceDraft = { name: string; polygon: { type: 'Polygon'; coordinates: Coordinate[][] } }
export type Fence = FenceDraft & { geofence_id: number; version: number }
export type Alert = {
  alert_id: number
  kind: string
  dev_id: number
  raised_at_ms: number
  cleared_at_ms: number | null
}
export type Delivery = {
  delivery_id: number
  dev_id: number
  status: 'pending' | 'sent' | 'acknowledged' | 'unconfirmed'
  attempts: number
}
export type Message = { message_id: number; text: string; deliveries: Delivery[] }
export type Snapshot = {
  seq: number
  server_time_ms: number
  config: {
    trail_window_minutes: number
    max_text_chars: number
    comms_loss_moving_s: number
    comms_loss_still_s: number
  }
  devices: Device[]
  trackers: Tracker[]
  trails: Record<string, Point[]>
  alerts: { active: Alert[]; recent: Alert[] }
  geofences: Fence[]
  messages: Message[]
  gateway: { connected: boolean; radio_profile: string | null }
  services: Record<string, boolean>
}
export type Change = {
  type: 'change'
  seq: number
  entity: string
  key: string
  op: 'upsert' | 'delete'
  data: unknown
}
export type LiveFrame =
  | Change
  | { type: 'resync' }
  | { type: 'health'; services: Snapshot['services']; gateway: Snapshot['gateway'] }
  | { type: 'heartbeat'; seq: number; server_time_ms: number }

export class ApiError extends Error {
  status: number
  constructor(status: number, detail: string) {
    super(detail)
    this.status = status
  }
}

export async function request<T>(
  path: string,
  method = 'GET',
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const write = method !== 'GET'
  const response = await fetch(`/api/v1${path}`, {
    method,
    credentials: 'same-origin',
    signal,
    headers: write ? { 'Content-Type': 'application/json' } : undefined,
    body: write ? JSON.stringify(body ?? {}) : undefined,
  })
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}))
    throw new ApiError(
      response.status,
      problem.errors?.[0]?.detail ?? problem.detail ?? `Request failed (${response.status})`,
    )
  }
  return response.status === 204 ? (undefined as T) : response.json()
}

function replace<T>(rows: T[], matches: (row: T) => boolean, row: T, remove: boolean): T[] {
  if (remove) return rows.filter((value) => !matches(value))
  return rows.some(matches) ? rows.map((value) => (matches(value) ? row : value)) : [...rows, row]
}

export function applyChange(snapshot: Snapshot, change: Change): Snapshot | null {
  if (change.seq <= snapshot.seq) return snapshot
  if (change.seq !== snapshot.seq + 1) return null
  const next = { ...snapshot, seq: change.seq }
  const id = Number(change.key)
  const remove = change.op === 'delete'
  switch (change.entity) {
    case 'device':
      next.devices = replace(next.devices, (d) => d.dev_id === id, change.data as Device, remove)
      break
    case 'tracker':
      next.trackers = replace(next.trackers, (t) => t.dev_id === id, change.data as Tracker, remove)
      break
    case 'geofence':
      next.geofences = replace(
        next.geofences,
        (f) => f.geofence_id === id,
        change.data as Fence,
        remove,
      )
      break
    case 'message':
      next.messages = replace(
        next.messages,
        (m) => m.message_id === id,
        change.data as Message,
        remove,
      )
        .sort((a, b) => b.message_id - a.message_id)
        .slice(0, 50)
      break
    case 'delivery':
      next.messages = next.messages.map((m) =>
        m.deliveries.some((d) => d.delivery_id === id)
          ? {
              ...m,
              deliveries: replace(
                m.deliveries,
                (d) => d.delivery_id === id,
                change.data as Delivery,
                remove,
              ),
            }
          : m,
      )
      break
    case 'alert': {
      const alert = change.data as Alert
      next.alerts = {
        active: replace(
          next.alerts.active,
          (a) => a.alert_id === id,
          alert,
          remove || alert.cleared_at_ms !== null,
        ),
        recent: replace(next.alerts.recent, (a) => a.alert_id === id, alert, remove)
          .sort((a, b) => b.alert_id - a.alert_id)
          .slice(0, 50),
      }
      break
    }
    case 'trail_point': {
      const [dev, time] = change.key.split(':').map(Number)
      const point = (change.data as { point: Point }).point
      const key = String(dev)
      next.trails = {
        ...next.trails,
        [key]: replace(next.trails[key] ?? [], (p) => p[0] === time, point, remove).sort(
          (a, b) => a[0] - b[0],
        ),
      }
      break
    }
    case 'gateway':
      next.gateway = change.data as Snapshot['gateway']
      break
  }
  return next
}

const LOOKALIKES: Record<string, string> = {
  '\u2018': "'",
  '\u2019': "'",
  '\u201c': '"',
  '\u201d': '"',
  '\u2013': '-',
  '\u2014': '-',
  '\u2026': '...',
  '\u00a0': ' ',
}
export function normalizeMessage(text: string): string {
  return Array.from(text, (char) => LOOKALIKES[char] ?? char)
    .join('')
    .slice(0, 48)
}

export function messageReference(): string {
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), (value) =>
    value.toString(16).padStart(2, '0'),
  ).join('')
}
