import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { ApiError, messageReference, normalizeMessage, request } from './api'
import type { Coordinate, Fence, FenceDraft, Snapshot } from './api'
import { MapPanel } from './MapPanel'
import { useLive } from './live'
import './app.css'

const alertNames: Record<string, string> = {
  sos: 'SOS',
  man_down: 'Man-down',
  comms_loss: 'Communications lost',
  geofence_enter: 'Entered geofence',
  geofence_exit: 'Exited geofence',
}
const deliveryNames = {
  pending: 'Pending',
  sent: 'Sent',
  acknowledged: 'Acknowledged',
  unconfirmed: 'Unconfirmed',
}
const errorText = (error: unknown) => (error instanceof Error ? error.message : 'Request failed')
const label = (snapshot: Snapshot, id: number) =>
  snapshot.devices.find((d) => d.dev_id === id)?.label ?? `Tracker ${id}`

type Draft = { id?: number; name: string; points: Coordinate[] }

function Dashboard({
  snapshot,
  status,
  clockOffset,
  signOut,
}: {
  snapshot: Snapshot
  status: string
  clockOffset: number
  signOut: () => void
}) {
  const [draft, setDraft] = useState<Draft | null>(null)
  const [fenceError, setFenceError] = useState('')
  const [fenceBusy, setFenceBusy] = useState(false)
  const [fenceSeq, setFenceSeq] = useState<number | null>(null)
  const [messageSeq, setMessageSeq] = useState<number | null>(null)
  const [messageBusy, setMessageBusy] = useState(false)
  const [text, setText] = useState('')
  const [recipients, setRecipients] = useState<number[]>([])
  const [messageError, setMessageError] = useState('')
  const [pending, setPending] = useState<{ serialized: string; ref: string } | null>(null)
  const [trailMinutes, setTrailMinutes] = useState(30)
  const [older, setOlder] = useState<Snapshot['trails']>({})
  const [trailError, setTrailError] = useState('')
  const [wall, setWall] = useState(Date.now)
  const now = wall + clockOffset
  const trailKey = snapshot.devices.map((d) => d.dev_id).join(',')
  const enabled = snapshot.devices.filter((d) => d.enabled)
  const showTextError = text.length > 0 && !/^[\x20-\x7e]+$/.test(text)
  const alerts = Array.from(
    new Map(
      [...snapshot.alerts.recent, ...snapshot.alerts.active].map((a) => [a.alert_id, a]),
    ).values(),
  ).sort(
    (a, b) =>
      Number(a.cleared_at_ms !== null) - Number(b.cleared_at_ms !== null) ||
      b.raised_at_ms - a.raised_at_ms ||
      b.alert_id - a.alert_id,
  )
  useEffect(() => {
    const timer = window.setInterval(() => setWall(Date.now()), 1000)
    return () => window.clearInterval(timer)
  }, [])
  useEffect(() => {
    if (fenceSeq !== null && snapshot.seq >= fenceSeq) {
      // A committed socket update confirms the external write.
      // oxlint-disable-next-line react/set-state-in-effect
      setDraft(null)
      setFenceSeq(null)
    }
    if (messageSeq !== null && snapshot.seq >= messageSeq) {
      setText('')
      setPending(null)
      setMessageSeq(null)
    }
  }, [snapshot.seq, fenceSeq, messageSeq])
  useEffect(() => {
    const abort = new AbortController()
    // Clear results from the previous query before fetching the new window.
    // oxlint-disable-next-line react/set-state-in-effect
    setTrailError('')
    setOlder({})
    if (trailMinutes <= 60 || !trailKey) return () => abort.abort()
    const end = Date.now() + clockOffset
    void Promise.all(
      trailKey.split(',').map(async (id) => {
        const value = await request<{ points: Snapshot['trails'][string] }>(
          `/trackers/${id}/trail?from_ms=${Math.max(0, end - trailMinutes * 60_000)}&to_ms=${end}`,
          'GET',
          undefined,
          abort.signal,
        )
        return [id, value.points] as const
      }),
    )
      .then((entries) => {
        if (!abort.signal.aborted) setOlder(Object.fromEntries(entries))
      })
      .catch((error) => {
        if (!abort.signal.aborted) setTrailError(errorText(error))
      })
    return () => abort.abort()
  }, [trailMinutes, trailKey, clockOffset])
  const mapSnapshot = {
    ...snapshot,
    server_time_ms: now,
    trails: Object.fromEntries(
      snapshot.devices.map(({ dev_id }) => [
        dev_id,
        Array.from(
          new Map(
            [...(older[dev_id] ?? []), ...(snapshot.trails[dev_id] ?? [])].map((point) => [
              point[0],
              point,
            ]),
          ).values(),
        ).sort((a, b) => a[0] - b[0]),
      ]),
    ),
  }

  async function saveFence(event: FormEvent) {
    event.preventDefault()
    const start = draft?.points[0]
    if (!draft || !start || draft.points.length < 3) {
      setFenceError('Add at least three map points.')
      return
    }
    const body: FenceDraft = {
      name: draft.name,
      polygon: { type: 'Polygon', coordinates: [[...draft.points, start]] },
    }
    setFenceBusy(true)
    setFenceError('')
    try {
      const reply = await request<{ seq: number }>(
        draft.id === undefined ? '/geofences' : `/geofences/${draft.id}`,
        draft.id === undefined ? 'POST' : 'PUT',
        body,
      )
      setFenceSeq(reply.seq)
    } catch (error) {
      setFenceError(errorText(error))
    } finally {
      setFenceBusy(false)
    }
  }
  function editFence(fence: Fence) {
    setFenceError('')
    setDraft({
      id: fence.geofence_id,
      name: fence.name,
      points: (fence.polygon.coordinates[0] ?? []).slice(0, -1),
    })
  }
  async function deleteFence(id: number) {
    setFenceBusy(true)
    setFenceError('')
    try {
      await request(`/geofences/${id}`, 'DELETE')
    } catch (error) {
      setFenceError(errorText(error))
    } finally {
      setFenceBusy(false)
    }
  }
  async function sendMessage(event: FormEvent) {
    event.preventDefault()
    const selected = enabled
      .filter((d) => recipients.includes(d.dev_id))
      .map((d) => d.dev_id)
      .sort((a, b) => a - b)
    if (showTextError || !text || !selected.length) return
    const body = { text, recipients: selected }
    const serialized = JSON.stringify(body)
    const ref = pending?.serialized === serialized ? pending.ref : messageReference()
    setPending({ serialized, ref })
    setMessageBusy(true)
    setMessageError('')
    try {
      setMessageSeq(
        (await request<{ seq: number }>('/messages', 'POST', { client_ref: ref, ...body })).seq,
      )
    } catch (error) {
      setMessageError(errorText(error))
    } finally {
      setMessageBusy(false)
    }
  }
  const fenceLocked = fenceBusy || fenceSeq !== null
  const messageLocked = messageBusy || messageSeq !== null

  return (
    <main className="dashboard">
      <header className="topbar">
        <h1>Fireteam Link</h1>
        <div className="connection">
          <span data-live={status === 'live'}>{status === 'live' ? 'Live' : 'Reconnecting'}</span>
          <span>{snapshot.gateway.connected ? 'Gateway connected' : 'Gateway offline'}</span>
          <button onClick={signOut}>Sign out</button>
        </div>
      </header>
      <div className="workspace">
        <section className="panel map-panel" aria-label="Map and geofences">
          <div className="panel-heading">
            <h2>Tracker map</h2>
            <label>
              Trail{' '}
              <select
                value={trailMinutes}
                onChange={(e) => setTrailMinutes(Number(e.target.value))}
              >
                <option value={10}>10 minutes</option>
                <option value={30}>30 minutes</option>
                <option value={60}>1 hour</option>
                <option value={360}>6 hours</option>
                <option value={43200}>All retained</option>
              </select>
            </label>
          </div>
          {trailError && <p role="alert">{trailError}</p>}
          <MapPanel
            snapshot={mapSnapshot}
            trailMinutes={trailMinutes}
            draft={draft?.points ?? null}
            onMapClick={(point) => {
              if (!fenceLocked)
                setDraft((d) =>
                  d && d.points.length < 199 ? { ...d, points: [...d.points, point] } : d,
                )
            }}
          />
          <div className="fences">
            <div className="panel-heading">
              <h3>Geofences</h3>
              <button
                disabled={fenceLocked || draft !== null}
                onClick={() => {
                  setFenceError('')
                  setDraft({ name: '', points: [] })
                }}
              >
                New geofence
              </button>
            </div>
            {fenceError && (
              <p className="error" role="alert">
                {fenceError}
              </p>
            )}
            {draft && (
              <form className="draft" onSubmit={(event) => void saveFence(event)}>
                <label>
                  Name{' '}
                  <input
                    required
                    maxLength={40}
                    value={draft.name}
                    disabled={fenceLocked}
                    onChange={(e) => setDraft({ ...draft, name: e.target.value })}
                  />
                </label>
                <p>Click the map to add corners. {draft.points.length} points in draft.</p>
                <div className="actions">
                  <button
                    type="button"
                    disabled={fenceLocked || !draft.points.length}
                    onClick={() => setDraft({ ...draft, points: draft.points.slice(0, -1) })}
                  >
                    Undo point
                  </button>
                  <button
                    type="button"
                    disabled={fenceLocked || !draft.points.length}
                    onClick={() => setDraft({ ...draft, points: [] })}
                  >
                    Redraw
                  </button>
                  <button
                    type="button"
                    disabled={fenceLocked}
                    onClick={() => {
                      setDraft(null)
                      setFenceError('')
                    }}
                  >
                    Cancel
                  </button>
                  <button className="primary" disabled={fenceLocked}>
                    {fenceSeq !== null ? 'Confirming…' : 'Save geofence'}
                  </button>
                </div>
              </form>
            )}
            {snapshot.geofences.length ? (
              <ul className="rows">
                {snapshot.geofences.map((f) => (
                  <li key={f.geofence_id}>
                    <span>{f.name}</span>
                    <div className="actions">
                      <button disabled={fenceLocked || draft !== null} onClick={() => editFence(f)}>
                        Edit
                      </button>
                      <button
                        disabled={fenceLocked || draft !== null}
                        onClick={() => void deleteFence(f.geofence_id)}
                      >
                        Delete
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="empty">No saved geofences.</p>
            )}
          </div>
        </section>
        <aside className="sidebar">
          <section className="panel">
            <h2>Trackers</h2>
            {!snapshot.devices.length && <p className="empty">No trackers configured.</p>}
            <div className="tracker-list">
              {snapshot.devices.map((d) => {
                const t = snapshot.trackers.find((tracker) => tracker.dev_id === d.dev_id)
                const seconds =
                  t?.last_seen_at_ms == null
                    ? null
                    : Math.max(0, Math.floor((now - t.last_seen_at_ms) / 1000))
                const stale =
                  seconds !== null &&
                  seconds >=
                    (t?.moving
                      ? snapshot.config.comms_loss_moving_s
                      : snapshot.config.comms_loss_still_s)
                return (
                  <article className="tracker" key={d.dev_id}>
                    <h3>{d.label}</h3>
                    <span className={t?.comms_lost || stale ? 'warning' : 'muted'}>
                      {!d.enabled
                        ? 'Disabled'
                        : t?.comms_lost
                          ? 'Communications lost'
                          : stale
                            ? 'Stale'
                            : t?.moving
                              ? 'Moving'
                              : t
                                ? 'Still'
                                : 'Waiting for data'}
                    </span>
                    <dl>
                      <div>
                        <dt>Position</dt>
                        <dd>
                          {t?.fix ? `${t.fix.lat.toFixed(5)}, ${t.fix.lon.toFixed(5)}` : 'Unknown'}
                        </dd>
                      </div>
                      <div>
                        <dt>GNSS</dt>
                        <dd>
                          {t?.fix?.valid ? 'Valid fix' : t?.fix ? 'Last known fix' : 'No fix'}
                        </dd>
                      </div>
                      <div>
                        <dt>Battery</dt>
                        <dd className={t?.flags.low_battery ? 'warning' : ''}>
                          {t?.battery_v == null ? 'Unknown' : `${t.battery_v.toFixed(2)} V`}
                          {t?.flags.low_battery ? ' · Low' : ''}
                        </dd>
                      </div>
                      <div>
                        <dt>Last seen</dt>
                        <dd>{seconds === null ? 'Never' : `${seconds} s ago`}</dd>
                      </div>
                    </dl>
                  </article>
                )
              })}
            </div>
          </section>
          <section className="panel">
            <h2>Alerts</h2>
            {!alerts.length ? (
              <p className="empty">No alerts.</p>
            ) : (
              <ul className="feed">
                {alerts.map((a) => (
                  <li key={a.alert_id}>
                    <strong>{alertNames[a.kind] ?? a.kind}</strong>
                    <span>
                      {label(snapshot, a.dev_id)} · {new Date(a.raised_at_ms).toLocaleTimeString()}{' '}
                      · {a.cleared_at_ms === null ? 'Active' : 'Recorded'}
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section className="panel">
            <h2>Messages</h2>
            <form onSubmit={(event) => void sendMessage(event)}>
              <label>
                Message{' '}
                <textarea
                  rows={2}
                  value={text}
                  disabled={messageLocked}
                  onChange={(e) => setText(normalizeMessage(e.target.value))}
                />
              </label>
              <span className="muted">{text.length}/48</span>
              {showTextError && (
                <p className="error" role="alert">
                  Use printable ASCII characters.
                </p>
              )}
              <fieldset disabled={messageLocked}>
                <legend>Recipients</legend>
                {enabled.map((d) => (
                  <label className="recipient" key={d.dev_id}>
                    <input
                      type="checkbox"
                      checked={recipients.includes(d.dev_id)}
                      onChange={(e) =>
                        setRecipients((ids) =>
                          e.target.checked
                            ? [...ids, d.dev_id]
                            : ids.filter((id) => id !== d.dev_id),
                        )
                      }
                    />
                    {d.label}
                  </label>
                ))}
              </fieldset>
              {messageError && (
                <p className="error" role="alert">
                  {messageError}
                </p>
              )}
              <button
                className="primary"
                disabled={
                  messageLocked ||
                  showTextError ||
                  !text ||
                  !enabled.some((d) => recipients.includes(d.dev_id))
                }
              >
                {messageSeq !== null ? 'Confirming…' : 'Send message'}
              </button>
            </form>
            {snapshot.messages.length > 0 && (
              <ul className="feed messages">
                {snapshot.messages.map((m) => (
                  <li key={m.message_id}>
                    <strong>{m.text}</strong>
                    {m.deliveries.map((d) => (
                      <span key={d.delivery_id}>
                        {label(snapshot, d.dev_id)} · {deliveryNames[d.status]} ({d.attempts})
                      </span>
                    ))}
                  </li>
                ))}
              </ul>
            )}
          </section>
        </aside>
      </div>
    </main>
  )
}

export default function App() {
  const [run, setRun] = useState(0)
  const { snapshot, status, clockOffset } = useLive(run)
  const [passphrase, setPassphrase] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function login(event: FormEvent) {
    event.preventDefault()
    setBusy(true)
    setError('')
    try {
      await request('/session', 'POST', { passphrase })
      setPassphrase('')
      setRun((n) => n + 1)
    } catch (cause) {
      setError(errorText(cause))
    } finally {
      setBusy(false)
    }
  }
  async function signOut() {
    try {
      await request('/session', 'DELETE')
      setRun((n) => n + 1)
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 401) setRun((n) => n + 1)
      else setError(errorText(cause))
    }
  }
  if (snapshot)
    return (
      <>
        <Dashboard
          snapshot={snapshot}
          status={status}
          clockOffset={clockOffset}
          signOut={() => void signOut()}
        />
        {error && (
          <p className="error notice" role="alert">
            {error}
          </p>
        )}
      </>
    )
  return (
    <main className="entry">
      <section className="panel login">
        <h1>Fireteam Link</h1>
        {status === 'sign-in' ? (
          <form onSubmit={(event) => void login(event)}>
            <label>
              Operator passphrase{' '}
              <input
                type="password"
                autoComplete="current-password"
                required
                value={passphrase}
                onChange={(event) => setPassphrase(event.target.value)}
              />
            </label>
            {error && (
              <p className="error" role="alert">
                {error}
              </p>
            )}
            <button className="primary" disabled={busy}>
              Sign in
            </button>
          </form>
        ) : status === 'replaced' ? (
          <p role="status">The dashboard is open on another screen.</p>
        ) : (
          <p role="status">
            {status === 'reconnecting' ? 'Reconnecting to the dashboard…' : 'Loading dashboard…'}
          </p>
        )}
      </section>
    </main>
  )
}
