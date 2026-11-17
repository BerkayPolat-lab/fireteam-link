# Phase 1 Plan: Pi and Browser Interface Contracts

This document plans the four "Pi and browser" milestones of Phase 1 in [`plan.md`](plan.md).
It records the suggested decision for each milestone, a trade-off table against the option that was considered and not chosen, and how the decision supports the goals and success metrics in [the proposal](Fireteam_Link_Implementation_Proposal.pdf).
It builds on [`phase1-radio-firmware-plan.md`](phase1-radio-firmware-plan.md) (packet layout, serial framing, timing) and [`phase1-security-ordering-plan.md`](phase1-security-ordering-plan.md) (keys, counters, replay window, logical IDs, sample ordering).
Each decision becomes a record in [`decisions/`](decisions/), and the interface details move into `protocol/`.

The code snippets illustrate shapes, interfaces, and configuration only.
They follow the `commandpost` Python style (Python 3.13, strict typing, ruff at 100 columns) and the `dashboard` TypeScript style.
They are not implementations, and nothing in this document is meant to be copied into the repository as-is.

## Contents

1. [Scope and inputs](#1-scope-and-inputs)
2. [Deliverables](#2-deliverables)
3. [P0: Command-post service architecture](#3-p0-command-post-service-architecture)
4. [P1: MQTT topics, payloads, and delivery settings](#4-p1-mqtt-topics-payloads-and-delivery-settings)
5. [P2: SQLite schema](#5-p2-sqlite-schema)
6. [P3: HTTP routes and snapshot plus WebSocket synchronization](#6-p3-http-routes-and-snapshot-plus-websocket-synchronization)
7. [P4: Local networking and time](#7-p4-local-networking-and-time)
8. [P5: Operator access control](#8-p5-operator-access-control)
9. [P6: Offline basemap](#9-p6-offline-basemap)
10. [P7: Trail retention](#10-p7-trail-retention)
11. [End-to-end flows and latency budget](#11-end-to-end-flows-and-latency-budget)
12. [How the decisions meet the proposal](#12-how-the-decisions-meet-the-proposal)
13. [Effect on the other Phase 1 plans](#13-effect-on-the-other-phase-1-plans)
14. [How the decisions will be validated](#14-how-the-decisions-will-be-validated)
15. [Work breakdown](#15-work-breakdown)
16. [Open questions](#16-open-questions)

## 1. Scope and inputs

### Milestones covered

- Define MQTT topics, payload formats, and delivery settings (QoS, retained messages).
- Design the SQLite schema for team status, trails, alerts, geofences, and command state.
- Define HTTP routes and the snapshot plus WebSocket synchronization model.
- Choose local networking, operator access control, offline basemap source, and trail retention.

### Fixed inputs from the proposal

| Requirement | Source |
| --- | --- |
| Pi services: ingest, team state and alert engine, command outbox, API and storage | Figure 1, section 03 |
| Stack: Python 3, pyserial, `cryptography`, paho-mqtt, asyncio, Shapely, Mosquitto, SQLite, FastAPI, WebSockets | Section 03, 04 |
| Dashboard: React, Vite, Leaflet, Leaflet.draw | Section 03, 04 |
| Mosquitto is the internal event bus between Pi services | Figure 1, section 03 |
| Application services own the state transitions; SQLite stores what the dashboard reads and what the outbox resumes from | Section 03, command-post services |
| FastAPI serves a team snapshot, accepts geofence edits and messages, and hands commands to the outbox | Section 03 |
| WebSockets push committed state changes, only after the corresponding commit | Section 03 |
| The dashboard loads a snapshot, applies live updates, and reacquires a snapshot after reconnecting | Section 03, browser dashboard |
| Drafts stay in the browser until submitted; afterward the dashboard shows server-confirmed state | Section 03, browser dashboard |
| Team state owns the field view and alerts, the outbox owns delivery status, the dashboard renders authoritative state from the Pi | Interface design decisions |
| The leader uses a browser on a local network, with no cellular coverage | Section 01, 02 |
| Alert latency: median under 3 s direct and under 6 s relayed | Section 05 |
| The evaluation compares tracker logs with command-post records | Section 05 |

### Fixed inputs from the other Phase 1 plans

| Input | Where it is defined |
| --- | --- |
| Message types `STATUS`, `SOS`, `MAN_DOWN`, `EVENT_ACK`, `COMMAND`, `COMMAND_ACK` and their body fields | Radio plan, D1 |
| `RADIO_RX` carries RSSI, SNR, frequency error, and gateway uptime; `TX_RESULT` reports each downlink; `HELLO` and `HEARTBEAT` report gateway health | Radio plan, D2 |
| Command retry schedule (3, 6, 12, 24, then 30 s, at most 8 attempts) and the communications-loss threshold `3 × interval × 1.1 + 2 s` | Radio plan, D4 |
| Command text is 1 to 48 characters of printable ASCII (`0x20` to `0x7E`) | Radio plan, D1 |
| Keys live in a `0600` keystore file read only by ingest; device IDs `0x01` to `0xFD`; `key_ver` per provisioning | Security plan, S1 |
| The Pi persists replay windows and downlink counters in SQLite, durably before a packet reaches the gateway | Security plan, S2, S3 |
| Urgent events are recorded once per `(dev_id, key_ver, event_id)` with a 10-minute recency rule; `cmd_id` per recipient and `key_ver` | Security plan, S5 |
| Positions are ordered by `fix_time`; late samples go to the trail only; geofences are evaluated only when the marker moves forward | Security plan, S6 |
| `hop_count` and `last_hop` are untrusted diagnostics that never affect state | Security plan, S4 |

### Out of scope

- Dashboard layout and visual design, which belong to Phase 9.
- Service implementations, which belong to Phases 5 to 8.
- systemd units and provisioning tooling, which belong to Phase 10; this plan only fixes the interfaces they must respect.

## 2. Deliverables

| Deliverable | Path |
| --- | --- |
| Decision record per decision (P0 to P7), numbered after the security records | `docs/decisions/0013-service-architecture.md` to `docs/decisions/0020-trail-retention.md` |
| MQTT section of the spec: topic tree, delivery settings, ACL rules | `protocol/spec.md` |
| JSON Schema per MQTT payload, with valid and invalid examples | `protocol/mqtt/*.schema.json`, `protocol/mqtt/examples/` |
| Reference SQLite schema | `protocol/storage/schema.sql` |
| HTTP contract | `protocol/api/openapi.yaml` |
| WebSocket message schemas and the written synchronization cases | `protocol/api/live.schema.json`, `protocol/api/sync-cases.md` |
| Pi-side values added to the machine-readable constants file | `protocol/constants` (format chosen with the radio track) |
| Network, access, and basemap procedures | `deploy/network/README.md`, `deploy/basemap/README.md` |

## 3. P0: Command-post service architecture

The four milestones depend on one structural choice: how the Pi services share state and how a committed change reaches the browser.
That choice is recorded first.

### Decision: separate services, one SQLite database with one writer per table, and a transactional change log

```
                 USB serial                       Mosquitto (127.0.0.1 only)
 Gateway ───────────────▶ ingest ── fl/v1/up/... ─────────▶ state ──┐
         ◀─────────────── ingest ◀─ fl/v1/down/... ──────── outbox ◀┤
                            │                                │      │
                            │        fl/v1/rpc/outbox ◀───── api    │
                            ▼                                ▼      ▼
                  ┌──────────────────── fireteam.db (SQLite, WAL) ────────────────┐
                  │ ingest tables │ state tables │ outbox tables │ api tables     │
                  │                  changes (append-only change log)              │
                  └───────────────────────────────────┬────────────────────────────┘
                                                      │ tail by seq
                                                      ▼
                                   api ── HTTP snapshot + WebSocket ──▶ dashboard
```

**Services.**
Each service is its own process and systemd unit, started as `python -m fireteam_link.<service>`, matching the packages in `commandpost/src/fireteam_link/`.

| Service | Owns (single writer of) | Talks to |
| --- | --- | --- |
| `ingest` | Device registry, link state (replay windows, downlink counters), accepted and rejected packet log, gateway status | Gateway over serial; bus |
| `state` | Tracker state, trail points, urgent events, alerts, geofence membership | Bus |
| `outbox` | Messages, deliveries, delivery attempts, `cmd_id` allocation | Bus |
| `api` | Geofences, operator sessions | Browser over HTTP and WebSocket; bus |
| `migrate` (one-shot) | Schema version | Runs before every other service starts |

**One database file.**
All services use `/var/lib/fireteam-link/fireteam.db` in WAL mode.
One file lets the API read a consistent snapshot across tracker state, alerts, geofences, and deliveries in a single read transaction, which separate files cannot guarantee.
Write volume is a few transactions per second, far below what SQLite handles with several writer processes.

**One writer per table.**
Each table has exactly one owning service, which is the only one allowed to insert, update, or delete rows in it.
Other services may read it.
This keeps the proposal's rule that application services own their state transitions, and it is enforced, not just agreed on: every service opens the database through `fireteam_link.storage`, which installs an SQLite authorizer that denies writes to tables the service does not own.

```python
# commandpost/src/fireteam_link/storage/ownership.py (illustrative shape only)
import sqlite3

OWNERS: dict[str, frozenset[str]] = {
    "ingest": frozenset({"devices", "device_link_state", "packets", "rejections", "gateway_status"}),
    "state": frozenset({"trackers", "trail_points", "urgent_events", "alerts", "geofence_membership"}),
    "outbox": frozenset({"messages", "deliveries", "delivery_attempts", "cmd_ids"}),
    "api": frozenset({"geofences", "sessions"}),
}
SHARED_APPEND_ONLY = frozenset({"changes"})
_WRITES = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}


def install_owner_guard(db: sqlite3.Connection, service: str) -> None:
    owned = OWNERS[service]

    def authorize(action: int, table: str | None, *_: object) -> int:
        if action not in _WRITES or table is None or table in owned:
            return sqlite3.SQLITE_OK
        if table in SHARED_APPEND_ONLY and action == sqlite3.SQLITE_INSERT:
            return sqlite3.SQLITE_OK
        if table in SHARED_APPEND_ONLY and service == "api":
            return sqlite3.SQLITE_OK  # the api purges the change log (P7)
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)
```

**Transactional change log.**
Every write that the dashboard must see also appends a row to `changes` in the same transaction.
The row carries a global sequence number and the full new state of the changed entity.
Because the row commits atomically with the change, a change is visible to the API if and only if it is committed, which is the proposal's "push after the corresponding commit" rule by construction.

The API tails `changes` in `seq` order and forwards rows to WebSocket clients.
Writers publish a small hint on `fl/v1/notify/commit` after each commit so the API wakes immediately; the API also polls every 500 ms, so a lost hint costs at most half a second and never a missed change.
The API never forwards MQTT payloads to the browser, so the order of hints from different services cannot reorder what clients see.

```python
# commandpost/src/fireteam_link/storage/changes.py (illustrative shape only)
import json
import sqlite3
import time

from fireteam_link.storage.entities import Entity  # tracker, trail_point, alert, geofence, ...


def record_change(db: sqlite3.Connection, entity: Entity, key: str, op: str, data: dict[str, object]) -> int:
    """Call inside the writer's transaction. Returns the change's seq."""
    row = db.execute(
        "INSERT INTO changes (committed_at_ms, entity, entity_key, op, data) "
        "VALUES (?, ?, ?, ?, ?) RETURNING seq",
        (time.time_ns() // 1_000_000, entity, key, op, json.dumps(data, separators=(",", ":"))),
    ).fetchone()
    return int(row[0])
```

SQLite serializes write transactions, so `seq` values are assigned in commit order, and a reader that sees `seq = n` has already seen every `seq < n`.

**Concurrency inside a service.**
Each service runs one asyncio event loop.
SQLite calls are blocking, so each service keeps one write connection on one dedicated worker thread and sends write units to it, which also serializes the service's own transactions.
paho-mqtt runs its network loop on its own thread and hands received messages to the event loop with `loop.call_soon_threadsafe`.

### Trade-offs (for reference)

| Aspect | Shared database, one writer per table, change log (chosen) | Database per service, API builds its own view from bus messages |
| --- | --- | --- |
| Consistent snapshot across trackers, alerts, and deliveries | One read transaction | Needs the API to keep a full second copy of every service's state |
| "Push after commit" | Guaranteed by the change row committing with the data | Depends on every service publishing after commit and on bus delivery order |
| Ordering seen by the browser | Total order by `seq` | Per-topic order only; changes from different services can interleave |
| Recovery after an API restart | Reread the database | Rebuild the view by replaying the bus, which keeps no history |
| Coupling between services | Shared schema, guarded by ownership | Only the bus contract |
| Write contention | Low at this traffic level; `busy_timeout` absorbs it | None |

| Aspect | Separate processes (chosen) | One process with an in-memory bus |
| --- | --- | --- |
| Matches the proposal's Mosquitto bus | Yes | No |
| A crash in one service | Restarted alone by systemd; others keep running | Takes everything down |
| Least privilege | Only ingest can read the keystore | Every component can read the keystore |
| Moving parts | Broker plus five units | One unit |

## 4. P1: MQTT topics, payloads, and delivery settings

### Decision: versioned topic tree, MQTT v5, QoS 1 with persistent sessions, no retained state, JSON payloads with schemas

**Broker.**
Mosquitto 2 listens only on `127.0.0.1:1883`, so the bus is never reachable from the Wi-Fi network.
Every service has its own username and password, and an ACL file limits each one to the topics it publishes and subscribes to.
Anonymous access is off.

```conf
# deploy/mosquitto/fireteam.conf (illustrative)
per_listener_settings false
listener 1883 127.0.0.1
allow_anonymous false
password_file /etc/mosquitto/fireteam.passwd   # generated at provisioning, never committed
acl_file /etc/mosquitto/fireteam.acl
persistence true
persistence_location /var/lib/mosquitto/
autosave_interval 60
max_queued_messages 5000
```

```conf
# deploy/mosquitto/fireteam.acl (illustrative)
user fl-ingest
topic write fl/v1/up/#
topic read  fl/v1/down/event-ack/+
topic read  fl/v1/down/command/+
topic write fl/v1/down/result/+
topic write fl/v1/notify/commit
topic write fl/v1/svc/ingest/online

user fl-state
topic read  fl/v1/up/status/+
topic read  fl/v1/up/urgent/+
topic write fl/v1/down/event-ack/+
topic read  fl/v1/notify/geofences
topic write fl/v1/notify/commit
topic write fl/v1/svc/state/online

user fl-outbox
topic read  fl/v1/up/command-ack/+
topic write fl/v1/down/command/+
topic read  fl/v1/down/result/+
topic read  fl/v1/rpc/outbox/submit
topic write fl/v1/rpc/reply/api
topic write fl/v1/notify/commit
topic write fl/v1/svc/outbox/online

user fl-api
topic write fl/v1/rpc/outbox/submit
topic read  fl/v1/rpc/reply/api
topic write fl/v1/notify/geofences
topic read  fl/v1/notify/commit
topic read  fl/v1/svc/+/online
topic write fl/v1/svc/api/online
```

**Topic tree.**
All topics start with `fl/v1/`, so a future incompatible payload change gets a new prefix instead of breaking running services.
`{dev}` is the tracker's decimal device ID.

| Topic | Publisher | Subscribers | QoS | Retained | Expiry | Purpose |
| --- | --- | --- | --- | --- | --- | --- |
| `fl/v1/up/status/{dev}` | ingest | state | 1 | No | None | Authenticated `STATUS` |
| `fl/v1/up/urgent/{dev}` | ingest | state | 1 | No | None | Every authenticated copy of `SOS` and `MAN_DOWN` |
| `fl/v1/up/command-ack/{dev}` | ingest | outbox | 1 | No | None | Authenticated `COMMAND_ACK` |
| `fl/v1/down/event-ack/{dev}` | state | ingest | 1 | No | 10 s | Request to send `EVENT_ACK` for a recorded event |
| `fl/v1/down/command/{dev}` | outbox | ingest | 1 | No | 10 s | Request to send one attempt of a `COMMAND` |
| `fl/v1/down/result/{dev}` | ingest | outbox | 1 | No | None | Outcome of a downlink attempt (`TX_RESULT`) |
| `fl/v1/rpc/outbox/submit` | api | outbox | 1 | No | 5 s | Submit an operator message (MQTT v5 request) |
| `fl/v1/rpc/reply/api` | outbox | api | 1 | No | 5 s | Reply, matched by correlation data |
| `fl/v1/notify/geofences` | api | state | 1 | No | None | A geofence was created, edited, or deleted |
| `fl/v1/notify/commit` | all writers | api | 0 | No | None | Hint that new change rows exist |
| `fl/v1/svc/{service}/online` | each service | api | 1 | Yes | None | Presence, with a retained last will of `false` |

**Delivery settings.**

- MQTT v5 everywhere, for message expiry, correlation data on the outbox request, and session expiry.
- Every service connects with a fixed client ID (`fl-state`, and so on), `clean_start = False`, and a session expiry of one hour.
  If a service restarts while the broker stays up, its QoS 1 messages are queued and delivered when it reconnects, so no status or urgent event is dropped during a restart.
- QoS 1 means a message can arrive twice, so every consumer is idempotent: transmissions carry `msg_key = "{dev}:{key_ver}:{counter}"`, urgent events are deduplicated by logical ID (S5), positions by `fix_time` (S6), and acknowledgments by `cmd_id`.
- Downlink requests expire after 10 s.
  A stale request would only cause a burst of late sends after an ingest restart; the outbox's own timers and the trackers' retries already cover anything that expired.
- Nothing carries state as a retained message except service presence.
  SQLite is the only source of truth, so a retained "latest position" would be a second copy that could disagree with it.

**Durability does not depend on the broker.**
Mosquitto saves its queue to disk only periodically, so a broker crash can lose queued messages.
The design accepts that because every loss is recovered from SQLite or by a retry:

| Lost message | Recovered by |
| --- | --- |
| `up/status` | The next report a few seconds later supersedes it |
| `up/urgent` | The tracker retries until it gets an `EVENT_ACK` (D4) |
| `up/command-ack` | The outbox retries the command; the tracker acknowledges the repeat with `result = 1` (S5) |
| `down/event-ack` | The tracker's next retry produces a new request |
| `down/command` | The outbox's next attempt is scheduled from SQLite |
| `notify/commit` | The API's 500 ms poll |

**Authorized downlinks.**
The proposal requires ingest to send only authorized downlinks.
Two checks make a downlink authorized:

1. The ACL allows only `fl-state` to publish `down/event-ack` and only `fl-outbox` to publish `down/command`.
2. Before encoding, ingest confirms that the request matches a committed record: the urgent event exists in `urgent_events`, or the delivery exists in `deliveries` with status `pending` or `sent`.
   Requesters publish only after committing, so the row is always there for a genuine request.

**Payload format.**
Payloads are compact UTF-8 JSON with a `schema` field naming the JSON Schema in `protocol/mqtt/`.
JSON is chosen because the volume is a few messages per second and it can be read with `mosquitto_sub` during bench tests.
Values keep the wire encoding (`lat_e7`, `battery_mv`, the raw `flags` byte), so nothing is rounded between ingest and storage; the API converts to display units.

```json
{
  "schema": "fl.up.urgent/1",
  "msg_key": "2:3:4127",
  "dev_id": 2,
  "key_ver": 3,
  "counter": 4127,
  "type": "SOS",
  "received_at_ms": 1794787201234,
  "link": { "rssi_dbm_x10": -874, "snr_db_x4": 29, "hop_count": 1, "last_hop": 3, "trusted": false },
  "body": {
    "event_id": 17, "attempt": 2, "fix_time": 1794787195,
    "lat_e7": 405000123, "lon_e7": -740000456, "flags": 5
  }
}
```

```json
{
  "schema": "fl.down.command/1",
  "request_id": "d-42-a3",
  "delivery_id": 42,
  "attempt": 3,
  "dev_id": 2,
  "key_ver": 3,
  "cmd_id": 9,
  "text": "Hold at checkpoint B"
}
```

The operator message submission uses MQTT v5 request and response, so the API can return the server-confirmed record in its HTTP response:

```python
# commandpost/src/fireteam_link/bus/rpc.py (illustrative shape only)
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties


async def submit_message(bus: Bus, submission: MessageSubmission) -> SubmitReply:
    correlation = new_correlation_id()
    props = Properties(PacketTypes.PUBLISH)
    props.ResponseTopic = "fl/v1/rpc/reply/api"
    props.CorrelationData = correlation
    props.MessageExpiryInterval = 5
    waiter = bus.expect_reply(correlation)
    await bus.publish("fl/v1/rpc/outbox/submit", submission.to_json(), qos=1, properties=props)
    return await asyncio.wait_for(waiter, timeout=3.0)  # raises TimeoutError -> HTTP 503
```

### Trade-offs (for reference)

| Aspect | QoS 1, persistent sessions, no retained state (chosen) | QoS 0 with retained latest values |
| --- | --- | --- |
| Message lost while a subscriber restarts | Queued by the broker | Lost; only the latest retained value survives |
| Duplicates | Possible; handlers are idempotent by design | None |
| Sources of truth | SQLite only | SQLite and retained topics can disagree |
| Urgent events during a state restart | Delivered after reconnect | Lost until the tracker retries |

| Aspect | JSON with schemas (chosen) | CBOR or Protocol Buffers |
| --- | --- | --- |
| Readability on the bench | `mosquitto_sub` shows it directly | Needs a decoder |
| Size and CPU | Larger, irrelevant at a few messages per second | Smaller |
| Contract checking | JSON Schema in CI, shared with the dashboard tooling | Generated code |

## 5. P2: SQLite schema

### Decision: STRICT tables, integer units, one owner per table, numbered SQL migrations run by a one-shot service

**Conventions.**

- Every table is `STRICT`, so a wrong type is an error instead of a silent conversion.
- Times are `INTEGER` milliseconds since the Unix epoch in UTC, with a `_ms` suffix; GNSS sample times stay in seconds as `fix_time`, as on the wire.
- Coordinates are `INTEGER` `lat_e7` and `lon_e7`, exactly as received.
- Every connection sets `journal_mode = WAL`, `synchronous = FULL`, `foreign_keys = ON`, and `busy_timeout = 5000`.
  `FULL` is required, not just preferred: S2 needs the downlink counter to be durable before a packet reaches the gateway, and with `NORMAL` a power cut could roll back a counter that was already used on air, which would reuse a GCM nonce.
- The database lives on the Pi's storage at `/var/lib/fireteam-link/fireteam.db`, on a high-endurance microSD card or a USB SSD (chosen in Phase 10).

**Migrations.**
Schema changes are numbered SQL files in `commandpost/src/fireteam_link/storage/migrations/` (`0001_initial.sql`, and so on), tracked with `PRAGMA user_version`.
Only the `migrate` one-shot unit applies them, before any other service starts, so two services never migrate at once.
Every other service checks `user_version` at startup and refuses to run against a schema it does not expect.
`protocol/storage/schema.sql` is the reference for the latest version, and a Phase 8 test checks that the migrated schema matches it exactly.

**Tables.**

| Table | Owner | Contents |
| --- | --- | --- |
| `devices` | ingest | Device ID, label (callsign), `key_ver`, enabled; synced from the keystore at startup, never holding keys |
| `device_link_state` | ingest | Uplink replay window, downlink counter and window per device and `key_ver` (S2, S3) |
| `packets` | ingest | One row per accepted uplink transmission: `msg_key`, type, receive time, RSSI, SNR, hop fields (untrusted) |
| `rejections` | ingest | One row per rejected frame: reason, claimed `src`, receive time |
| `gateway_status` | ingest | Single row: connected, `boot_id`, firmware, radio profile, last heartbeat counters |
| `trackers` | state | Latest view per tracker: last-seen, fix, position, speed, battery, flags, motion mode, communications loss |
| `trail_points` | state | Positions keyed by `(dev_id, fix_time)` (S6) |
| `urgent_events` | state | One row per logical event (S5), with first and last copy times and counters |
| `alerts` | state | SOS, man-down, communications-loss, geofence entry, geofence exit |
| `geofence_membership` | state | Inside or outside per geofence and tracker, with the version of the fence it was computed for |
| `messages` | outbox | Operator message text and its `client_ref` |
| `deliveries` | outbox | One per recipient: `cmd_id`, status, attempts, next attempt time, acknowledgment |
| `delivery_attempts` | outbox | One per send attempt: downlink counter, `TX_RESULT`, times |
| `cmd_ids` | outbox | Next `cmd_id` per device and `key_ver` (S5) |
| `geofences` | api | Polygon, name, version, soft-delete time |
| `sessions` | api | Hashed operator session tokens and expiry (P5) |
| `changes` | every writer appends; api purges | Change log (P0) |

**Selected definitions.**

```sql
-- protocol/storage/schema.sql (illustrative excerpt)

CREATE TABLE trackers (
    dev_id              INTEGER PRIMARY KEY REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    last_seen_at_ms     INTEGER,            -- refreshed only by authenticated traffic (S3)
    last_counter        INTEGER,            -- newest uplink counter applied to the fields below
    battery_mv          INTEGER,
    flags               INTEGER NOT NULL DEFAULT 0,
    moving              INTEGER NOT NULL DEFAULT 0 CHECK (moving IN (0, 1)),
    fix_time            INTEGER,            -- marker position, ordered by fix_time (S6)
    lat_e7              INTEGER,
    lon_e7              INTEGER,
    speed_cms           INTEGER,
    hdop_x10            INTEGER,
    sats                INTEGER,
    comms_lost          INTEGER NOT NULL DEFAULT 0 CHECK (comms_lost IN (0, 1))
) STRICT;

CREATE TABLE alerts (
    alert_id            INTEGER PRIMARY KEY,
    kind                TEXT NOT NULL CHECK (kind IN
                          ('sos', 'man_down', 'comms_loss', 'geofence_enter', 'geofence_exit')),
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    raised_at_ms        INTEGER NOT NULL,
    cleared_at_ms       INTEGER,            -- NULL while active; equal to raised_at_ms for geofence alerts
    key_ver             INTEGER,            -- with event_id, the urgent event behind an sos or man_down alert
    event_id            INTEGER,
    geofence_id         INTEGER REFERENCES geofences(geofence_id),
    fix_time            INTEGER,
    lat_e7              INTEGER,
    lon_e7              INTEGER,
    UNIQUE (dev_id, key_ver, event_id)      -- one alert per logical event (S5)
) STRICT;

CREATE INDEX alerts_active ON alerts (cleared_at_ms) WHERE cleared_at_ms IS NULL;

CREATE TABLE geofences (
    geofence_id         INTEGER PRIMARY KEY,
    name                TEXT NOT NULL CHECK (length(name) BETWEEN 1 AND 40),
    polygon             TEXT NOT NULL,      -- GeoJSON Polygon, WGS 84, [lon, lat] order
    version             INTEGER NOT NULL DEFAULT 1,
    created_at_ms       INTEGER NOT NULL,
    updated_at_ms       INTEGER NOT NULL,
    deleted_at_ms       INTEGER             -- soft delete, so past alerts keep their reference
) STRICT;

CREATE TABLE deliveries (
    delivery_id         INTEGER PRIMARY KEY,
    message_id          INTEGER NOT NULL REFERENCES messages(message_id),
    dev_id              INTEGER NOT NULL REFERENCES devices(dev_id),
    key_ver             INTEGER NOT NULL,
    cmd_id              INTEGER NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('pending', 'sent', 'acknowledged', 'unconfirmed')),
    attempts            INTEGER NOT NULL DEFAULT 0 CHECK (attempts BETWEEN 0 AND 8),
    next_attempt_at_ms  INTEGER,
    acked_at_ms         INTEGER,
    ack_result          INTEGER,            -- 0 accepted now, 1 duplicate (S5)
    UNIQUE (message_id, dev_id),
    UNIQUE (dev_id, key_ver, cmd_id)
) STRICT;

CREATE TABLE changes (
    seq                 INTEGER PRIMARY KEY AUTOINCREMENT,  -- never reused, even after purges
    committed_at_ms     INTEGER NOT NULL,
    entity              TEXT NOT NULL,
    entity_key          TEXT NOT NULL,
    op                  TEXT NOT NULL CHECK (op IN ('upsert', 'delete')),
    data                TEXT NOT NULL CHECK (json_valid(data))
) STRICT;
```

**Ordering of non-position fields.**
S6 orders positions by `fix_time`.
Battery, flags, and motion mode come from the same packets but describe the tracker at send time, so a late relayed `STATUS` must not overwrite newer values.
They are applied only when `(key_ver, counter)` is newer than `trackers.last_counter` for the same tracker.
Counters are authenticated and strictly increase per tracker and key (S2), so this is exact.

**Clearing urgent alerts.**
An `SOS` or `MAN_DOWN` alert is cleared when a `STATUS` arrives whose flags no longer show `SOS_ACTIVE` or `MAN_DOWN_ACTIVE` and whose counter is newer than the newest copy of that event.
A status sent before the SOS but delivered after it therefore cannot clear the alert.
A communications-loss alert is cleared by the next authenticated packet from that tracker.

**No operator acknowledgment or dismissal.**
Operators cannot acknowledge, dismiss, or clear alerts.
Alerts are raised and cleared only by the state service's rules above, so the dashboard stays a pure view of the Pi's authoritative state and the API has no alert-changing route.
Geofence entry and exit alerts are events rather than conditions, so they never stay active; they remain in the alert history.

### Trade-offs (for reference)

| Aspect | Integer units and millisecond epochs (chosen) | Floats and ISO 8601 text |
| --- | --- | --- |
| Loss between wire and storage | None | Rounding of coordinates |
| Comparisons and indexes | Integer compare | String compare, timezone mistakes possible |
| Reading the database by hand | Needs conversion | Readable |

| Aspect | Migrations by a one-shot unit (chosen) | Each service migrates on startup |
| --- | --- | --- |
| Two services migrating at once | Impossible | Possible after a reboot, needs locking |
| A failed migration | Stops before any service runs | Leaves services running against a half-migrated schema |

## 6. P3: HTTP routes and snapshot plus WebSocket synchronization

### Decision: versioned JSON routes, a snapshot carrying a sequence number, and a WebSocket that resumes from that number

**HTTP routes.**
All routes are under `/api/v1`, exchange JSON, and report errors as RFC 9457 problem details.
Every route except `POST /session` and `GET /health` requires an operator session (P5).

| Method and path | Purpose | Success | Notable errors |
| --- | --- | --- | --- |
| `POST /session` | Log in with the operator passphrase | 204, sets the session cookie | 401, 429 |
| `DELETE /session` | Log out | 204 | |
| `GET /session` | Check the current session | 200 | 401 |
| `GET /health` | Service presence, gateway link, clock skew | 200 | |
| `GET /snapshot` | Full current view with its `seq` | 200 | |
| `GET /trackers/{dev_id}/trail?from_ms=&to_ms=` | Trail older than the snapshot window | 200 | 404, 422 |
| `GET /alerts?before_id=&limit=` | Alert history, newest first | 200 | |
| `POST /geofences` | Create a geofence | 201 with the geofence and `seq` | 422 |
| `PUT /geofences/{id}` | Replace a geofence's shape or name | 200 with the geofence and `seq` | 404, 422 |
| `DELETE /geofences/{id}` | Delete a geofence | 200 with `seq` | 404 |
| `POST /messages` | Send a message to one or more trackers | 201 with the message, deliveries, and `seq` | 409, 422, 503 |
| `GET /messages?before_id=&limit=` | Message history with delivery status | 200 | |
| `WS /live` | Live changes | | 4401 close code without a session, 4409 when replaced by a newer connection |
| `GET /tiles/{name}.pmtiles` | Basemap archive with HTTP range support (P6) | 200 or 206 | 416 |

- **Validation.**
  A geofence is a GeoJSON `Polygon` with one ring, 4 to 200 positions, valid and simple according to Shapely, and an area between 100 m² and 100 km².
  Leaflet.draw's polygon and rectangle tools produce this; its circle tool is disabled because a circle is not GeoJSON.
  A message text is 1 to 48 characters of printable ASCII (`0x20` to `0x7E`), and recipients are enabled trackers; "everyone" is expanded by the outbox into one delivery per enabled tracker, because there is no broadcast key (S1).
- **Message characters.**
  While the operator types, the dashboard converts common typographic look-alikes to ASCII (`’` and `‘` to `'`, `“` and `”` to `"`, en and em dashes to `-`, `…` to `...`, non-breaking spaces to spaces), so pasted or autocorrected text still sends as shown.
  Any other character outside the range is marked in the text box and blocks sending, and the counter shows characters left out of 48.
  The API does not convert anything: it rejects any text outside the range with 422, so the rule has one authority and the dashboard's conversion is only a convenience.
- **Idempotent submission.**
  `POST /messages` carries a `client_ref` generated in the browser.
  Repeating a request with the same `client_ref` and body returns the original result, so a retried request after a dropped connection never sends the message twice; the same `client_ref` with a different body returns 409.
- **One screen, so no edit conflicts.**
  The dashboard runs on one screen at a time (P5), so two clients can never edit the same geofence at once, and edits need no version check.
  Each saved edit still increases the geofence's `version`, which state uses to tell which shape a membership was computed for.
- **Confirmation.**
  Every successful write returns the `seq` of its change row.
  The dashboard treats the write as confirmed once it has applied that `seq` from the live stream, so the screen always shows server state, never a guess.

```python
# commandpost/src/fireteam_link/api/routes.py (illustrative shape only)
router = APIRouter(prefix="/api/v1", dependencies=[Depends(require_operator)])


@router.get("/snapshot")
def get_snapshot(db: ReadDb) -> Snapshot:
    with db.read_transaction():  # one consistent view, including max(seq)
        return Snapshot.load(db, trail_minutes=SNAPSHOT_TRAIL_MINUTES)


@router.put("/geofences/{geofence_id}")
def replace_geofence(
    geofence_id: int, body: GeofenceIn, db: WriteDb, bus: BusDep
) -> GeofenceWritten:
    with db.write_transaction():
        fence = geofences.replace(db, geofence_id, body)  # 404 if missing or deleted; version + 1
        seq = record_change(db, "geofence", str(geofence_id), "upsert", fence.as_change())
    bus.publish_hint("fl/v1/notify/geofences", {"geofence_id": geofence_id, "version": fence.version})
    return GeofenceWritten(geofence=fence, seq=seq)
```

**Snapshot.**
`GET /snapshot` reads everything in one read transaction, so its content matches its `seq` exactly.

```json
{
  "seq": 18234,
  "server_time_ms": 1794787260000,
  "config": { "trail_window_minutes": 60, "max_text_chars": 48, "comms_loss_moving_s": 35, "comms_loss_still_s": 200 },
  "devices": [{ "dev_id": 2, "label": "T2", "enabled": true }],
  "trackers": [{ "dev_id": 2, "last_seen_at_ms": 1794787255120, "fix": { "valid": true, "fix_time": 1794787254,
                 "lat": 40.5000123, "lon": -74.0000456, "speed_mps": 1.4, "hdop": 0.9, "sats": 11 },
                 "battery_v": 4.012, "moving": true, "flags": { "sos_active": false, "imu_fault": false },
                 "comms_lost": false }],
  "trails": { "2": [[1794787194, 40.4999801, -74.0000102]] },
  "alerts": { "active": [], "recent": [] },
  "geofences": [],
  "messages": [],
  "gateway": { "connected": true, "radio_profile": "FL1" },
  "services": { "ingest": true, "state": true, "outbox": true, "api": true }
}
```

**WebSocket protocol.**

| Direction | Message | Meaning |
| --- | --- | --- |
| Client to server | `{"type": "subscribe", "after_seq": n}` | Send every change with `seq > n`, then live changes |
| Server to client | `{"type": "change", "seq", "committed_at_ms", "entity", "key", "op", "data"}` | One committed change, full entity state |
| Server to client | `{"type": "heartbeat", "seq", "server_time_ms"}` | Every 10 s; `seq` is the newest committed change |
| Server to client | `{"type": "health", "services", "gateway", "clock_skew_s"}` | Presence changes; not part of the change log |
| Server to client | `{"type": "resync", "reason"}` | The client must load a new snapshot; the server then closes |

**Synchronization rules.**

1. On every connect and reconnect, the client loads `GET /snapshot`, then opens `/live` and subscribes with `after_seq = snapshot.seq`.
   This is the proposal's "reacquire a snapshot after reconnecting".
2. The server replays every change after `after_seq` from the `changes` table, then streams new ones.
   Changes committed between the snapshot read and the subscription are in the replay, so there is no gap and no race.
3. The client applies a change only if its `seq` is exactly one more than the last applied `seq`.
   A duplicate or older `seq` is ignored; a jump means a missed change, and the client resynchronizes.
4. A heartbeat whose `seq` is ahead of the last applied `seq` for two heartbeats in a row also triggers a resync, which catches a silently stalled stream.
5. No message for 25 s means the connection is dead; the client reconnects with backoff from 0.5 s up to 5 s.
6. If a client falls 500 changes behind, the server sends `resync` and closes rather than buffering without limit.
7. If `after_seq` is older than the oldest retained change (P7), the server sends `resync`.

Because every change carries the entity's full state rather than a delta, applying a change twice has no effect, and the client's store is a plain map per entity type.

```ts
// dashboard/src/api/live.ts (illustrative shape only)
export function applyChange(store: Store, msg: ChangeMessage): ApplyResult {
  if (msg.seq <= store.seq) return "ignored";
  if (msg.seq !== store.seq + 1) return "resync";
  const table = store.entities[msg.entity];
  if (msg.op === "delete") table.delete(msg.key);
  else table.set(msg.key, msg.data);
  store.seq = msg.seq;
  return "applied";
}

// Drafts live outside the server store and are never merged into it.
export interface Drafts {
  geofences: Map<string, GeofenceDraft>; // keyed by a local ID until the server assigns one
  message?: { text: string; recipients: number[]; clientRef: string; awaitingSeq?: number };
}
```

**Server time on the dashboard.**
"Last seen 12 s ago" is computed from the server's clock, using the offset between `server_time_ms` and the device clock at the last snapshot or heartbeat.
The leader's laptop may have a wrong clock without network time, and this keeps the display correct anyway.

### Trade-offs (for reference)

| Aspect | Snapshot plus resume from `seq` (chosen) | Snapshot, then live updates without sequence numbers |
| --- | --- | --- |
| Changes between snapshot and subscription | Replayed from the change log | Lost or applied twice, depending on timing |
| Detecting a missed update | Exact, from the `seq` gap | Not possible |
| Server work | A small table read per connect | None |

| Aspect | Full entity state in each change (chosen) | Field-level deltas |
| --- | --- | --- |
| Applying a change twice | Harmless | Can corrupt state |
| Message size | Slightly larger, under 1 KB per change | Smaller |
| Client logic | Replace by key | Per-field merge rules |

## 7. P4: Local networking and time

### Decision: the Pi is its own Wi-Fi access point with DHCP and local DNS, and keeps time with a battery-backed RTC

**Network.**

- The Pi's `wlan0` runs a WPA2-PSK access point through NetworkManager in shared mode, which provides DHCP and DNS through its built-in dnsmasq.
  WPA3 (SAE) is used instead if the Pi 5's Wi-Fi firmware supports it in access point mode, which Phase 10 checks.
- The Pi is always `10.42.0.1`, and local DNS answers `fireteam.lan` with that address, so the leader opens `http://fireteam.lan` or the IP.
  Multicast DNS (`.local`) is not relied on, so the name works the same on any laptop operating system without depending on its mDNS resolver.
- The band and channel are fixed in the network profile with the regulatory country set (2.4 GHz channel 6 by default, for range and device compatibility).
- `eth0` stays a normal DHCP client for maintenance and updates; no service needs it or the internet.
- The API listens on port 80 on all interfaces, and an nftables policy allows only DHCP, DNS, and HTTP on `wlan0`, plus SSH on `eth0`.
  Mosquitto stays on `127.0.0.1` (P1).
- The dashboard build is fully self-contained: fonts, scripts, styles, and map styling are bundled, and a CI check fails if the built files reference any external URL other than attribution links.

```sh
# deploy/network/README.md (illustrative excerpt)
nmcli connection add type wifi ifname wlan0 con-name fireteam-ap autoconnect yes \
  ssid "<team SSID>" 802-11-wireless.mode ap 802-11-wireless.band bg 802-11-wireless.channel 6 \
  ipv4.method shared ipv4.addresses 10.42.0.1/24 \
  wifi-sec.key-mgmt wpa-psk wifi-sec.psk "<generated at provisioning, never committed>"

# /etc/NetworkManager/dnsmasq-shared.d/fireteam.conf
address=/fireteam.lan/10.42.0.1
```

**Time.**
Without a powered real-time clock, a Raspberry Pi boots offline with the last saved time, which can be hours or days behind.
Several rules depend on wall-clock time: the 10-minute urgent recency rule (S5), receive timestamps for latency measurement, trail retention, and session expiry.
The Raspberry Pi 5 has a real-time clock built into its power-management chip, so the decision is to use it with the official RTC backup battery (a rechargeable Panasonic ML-2020 cell) on the board's `BAT` header.
Charging the cell is off by default, so the Pi's `config.txt` enables trickle charging with `dtparam=rtc_bbat_vchg=3000000`.
The clock is set whenever the Pi has network time and keeps time while the Pi is unpowered between deployments.

As a check, ingest compares each authenticated `fix_time` with its own receive time and reports the median skew through `/health`.
The dashboard warns when the skew exceeds 5 s, which would point to a failed RTC.
Timers that measure intervals, such as communications loss, use the monotonic clock and are not affected by wall-clock steps.

### Trade-offs (for reference)

| Aspect | Pi as access point (chosen) | Pi joins a hotspot run by the leader's laptop |
| --- | --- | --- |
| Works with no other device | Yes | Needs the laptop's hotspot, which some operating systems only offer when the laptop has an upstream connection |
| Known address for the dashboard | Always `10.42.0.1` and `fireteam.lan` | Assigned by the laptop, varies |
| Laptop restarts or sleeps | The Pi's network and services keep running | The Pi loses its network until the laptop is back |
| Laptop's range from the Pi | Limited by the Pi's antenna | Same |

| Aspect | Built-in RTC with backup battery (chosen) | Set the clock from the first GNSS fix |
| --- | --- | --- |
| Correct time at boot | Yes | Only after a tracker gets a fix and reports in |
| Events before the first fix | Correct timestamps | Wrong timestamps, then a clock step |
| Clock steps during a deployment | None | One, which the S5 recency rule must tolerate |
| Extra hardware | The RTC backup battery | None |

## 8. P5: Operator access control

### Decision: Wi-Fi admission plus one operator passphrase, server-side sessions in an HttpOnly cookie, HTTP inside the protected network

**Layers.**

1. **Network admission.**
   Only devices with the access point's passphrase can reach the Pi.
2. **Operator login.**
   The dashboard asks for an operator passphrase, sent once to `POST /api/v1/session`.
   The Pi stores only a scrypt hash of it, using Python's `hashlib.scrypt`, in `/etc/fireteam-link/api.toml`, readable only by the `fl-api` user and set by the provisioning tool.
3. **Session.**
   A successful login creates a random 256-bit token, stored hashed in `sessions` and sent as a cookie with `HttpOnly`, `SameSite=Strict`, and `Path=/`.
   Sessions expire after 12 hours idle or 24 hours in total, and survive an API restart because they are in SQLite.
4. **Request checks.**
   State-changing requests must be JSON and carry an `Origin` that matches the Pi's host, and the WebSocket handshake checks the same cookie and `Origin`.
   Together with `SameSite=Strict`, this blocks cross-site requests and cross-site WebSocket hijacking.
5. **Throttling.**
   After 5 failed logins in a minute from one address, the API answers 429 for one minute, doubling up to 15 minutes.

The API also sends a strict Content Security Policy, which doubles as a guarantee that the dashboard makes no outside request:

```text
Content-Security-Policy: default-src 'self'; connect-src 'self'; img-src 'self' data: blob:;
  worker-src 'self' blob:; style-src 'self'; script-src 'self'; frame-ancestors 'none'
```

**One operator, one screen.**
There is one role: whoever logs in is the operator, with full rights.
The dashboard runs on the leader's laptop only, so the API keeps at most one operator session.
A new login ends the previous session, which lets the leader move to another browser or a replacement laptop without waiting for an expiry.
The API also accepts one `/live` connection at a time; a newer one, such as a second browser tab, replaces the older one, which is closed with code 4409 and shows that the dashboard is open elsewhere.

**No TLS, deliberately.**
Traffic stays inside a WPA2 or WPA3 network that only the team can join.
TLS without internet means a self-signed certificate or a private certificate authority installed on the leader's laptop, and the browser warnings and setup steps would get in the way in the field.
One consequence for the dashboard: plain HTTP is not a secure context, so browser features that require one are unavailable.
The dashboard therefore generates `client_ref` values with `crypto.getRandomValues` rather than `crypto.randomUUID`, and does not use a service worker.

```python
# commandpost/src/fireteam_link/api/auth.py (illustrative shape only)
def verify_passphrase(candidate: str, stored: ScryptHash) -> bool:
    derived = hashlib.scrypt(
        candidate.encode(), salt=stored.salt, n=stored.n, r=stored.r, p=stored.p, dklen=32
    )
    return hmac.compare_digest(derived, stored.digest)


def require_operator(request: Request, db: ReadDb) -> Session:
    token = request.cookies.get(SESSION_COOKIE)
    session = sessions.find_valid(db, token) if token else None
    if session is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED)
    if request.method not in SAFE_METHODS and not same_origin(request):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    return session
```

### Trade-offs (for reference)

| Aspect | HTTP inside the team's Wi-Fi (chosen) | HTTPS with a private certificate authority |
| --- | --- | --- |
| Setup on the leader's laptop | None | Install and trust the CA certificate |
| Protection from someone who knows the Wi-Fi passphrase | Can read traffic, including the operator passphrase at login | Cannot |
| Secure-context browser features | Unavailable | Available |
| Certificate expiry offline | Not applicable | Must be managed |

| Aspect | One operator session and one live connection (chosen) | Several sessions and screens |
| --- | --- | --- |
| Configuration | One passphrase, no roles | Roles or per-screen rights |
| Concurrent edits | Impossible, so no version checks or conflict screens | Need optimistic concurrency and conflict handling |
| A second screen in the command post | Not supported | Supported |

## 9. P6: Offline basemap

### Decision: a Protomaps vector basemap cut to the area of operations, stored as one PMTiles file on the Pi, drawn in Leaflet

**Source.**
The basemap comes from the Protomaps daily build of OpenStreetMap data, which is published for download and reuse under the ODbL with attribution.
Bulk downloading from `tile.openstreetmap.org` is forbidden by its tile usage policy, so that source is not an option.

**Preparation, on a machine with internet before deployment.**

```sh
# deploy/basemap/README.md (illustrative excerpt)
pmtiles extract https://build.protomaps.com/<YYYYMMDD>.pmtiles aoo.pmtiles \
  --bbox=<min_lon>,<min_lat>,<max_lon>,<max_lat> --maxzoom=15
pmtiles verify aoo.pmtiles
scp aoo.pmtiles fireteam-pi:/var/lib/fireteam-link/tiles/basemap.pmtiles
```

- Zoom 15 shows streets, paths, and buildings; Leaflet over-zooms the vector data to zoom 18 without blurring.
- The extract is one file, so copying, checking, and replacing it is simple, and the SD card does not hold thousands of small tile files.
- The bounding box and build date are recorded in the gate report for each field session.

**Serving.**
The API serves the file at `/api/v1/tiles/basemap.pmtiles`.
The browser reads only the byte ranges it needs, through Starlette's `FileResponse`, which supports HTTP range requests since Starlette 0.39.
No tile server process is needed.

**Drawing.**
The dashboard uses `protomaps-leaflet`, which renders the vector tiles inside Leaflet, so Leaflet and Leaflet.draw stay the map stack as the proposal specifies.
The `light` and `dark` styles follow the dashboard's theme.
The map shows the outline of the extract and warns when a tracker reports a position outside it.

```ts
// dashboard/src/map/basemap.ts (illustrative shape only)
import { leafletLayer } from "protomaps-leaflet";

export function addBasemap(map: L.Map, theme: "light" | "dark"): L.Layer {
  return leafletLayer({
    url: "/api/v1/tiles/basemap.pmtiles",
    flavor: theme,
    lang: "en",
    attribution: "© OpenStreetMap contributors, Protomaps",
  }).addTo(map);
}
```

**Optional imagery.**
Satellite or aerial imagery can be added later as a second, raster PMTiles file shown with the `pmtiles` library's `leafletRasterLayer`, if a source with suitable license terms covers the area of operations.
It is not part of Phase 1.

### Trade-offs (for reference)

| Aspect | Vector PMTiles via protomaps-leaflet (chosen) | Pre-rendered raster tiles |
| --- | --- | --- |
| Legal source available offline | Protomaps builds, ODbL | Must render your own from OSM data, or find a provider that allows bulk download |
| Size for a typical area | Small; vector data compresses well | Several times larger at the same zoom |
| Light and dark themes | Restyled in the browser | Two tile sets |
| Rendering cost on the leader's device | Higher, done in a canvas | Lowest |
| Fits Leaflet | Yes, through a plugin | Natively |

## 10. P7: Trail retention

### Decision: keep full-resolution trails for 30 days on the Pi, show the last 30 minutes by default, archive by mission

**Storage.**

| Data | Kept for | Purged by |
| --- | --- | --- |
| `trail_points` | 30 days at full resolution | state, hourly, in batches of 1,000 rows |
| `packets`, `rejections` | 30 days | ingest, hourly |
| `changes` | 24 hours (only needed to bridge reconnects) | api, hourly |
| `sessions` | Until expiry | api, hourly |
| Alerts, urgent events, messages, deliveries, attempts, geofences | Until the mission is archived | Never purged in place |

Trails are small enough that the limit is about keeping the database tidy, not about space.
At the highest cadence, three trackers produce at most 3 × 8,640 = 25,920 points a day; at roughly 100 bytes per row including its index, 30 days is under 80 MB.
Purges are not sent as changes to the browser; the dashboard trims trails to its own display window.

```sql
-- Run by state every hour (illustrative); repeated until it deletes fewer than 1,000 rows.
DELETE FROM trail_points
WHERE rowid IN (
    SELECT rowid FROM trail_points WHERE fix_time < :cutoff_s ORDER BY fix_time LIMIT 1000
);
```

**Display.**
The snapshot carries the last 60 minutes of each trail.
The dashboard shows the last 30 minutes by default, with choices of 10 minutes, 1 hour, 6 hours, and everything retained; longer windows are fetched with `GET /trackers/{dev_id}/trail`.

**Mission archive.**
An admin command stops the services, copies the database with `VACUUM INTO /var/lib/fireteam-link/archive/<date>-<name>.db`, starts a fresh database, and starts the services again.
Each field session in Phase 12 is archived this way, so the analysis compares tracker logs with one clean command-post record per session.

### Trade-offs (for reference)

| Aspect | 30 days full resolution plus mission archive (chosen) | Keep only the last few hours |
| --- | --- | --- |
| After-action review and evaluation data | Complete | Lost unless exported in time |
| Database size | Under 80 MB | Very small |
| Purge complexity | Hourly batch delete | Same |

## 11. End-to-end flows and latency budget

### SOS

1. The gateway forwards the packet in a `RADIO_RX` frame.
2. ingest stamps the receive time, checks and decrypts the packet, commits the replay window and a `packets` row, and publishes `fl/v1/up/urgent/{dev}`.
3. state records the event (S5); for a new event it creates the alert and a change row in the same transaction, then publishes `fl/v1/down/event-ack/{dev}` and a commit hint.
   For a recognized retry it only publishes the acknowledgment request.
4. ingest checks the event exists, takes and commits a downlink counter, and sends `EVENT_ACK` in a `RADIO_TX` frame.
5. The API reads the new change row and pushes it to every connected dashboard, which shows the alert.

Budget for the part the Pi and browser control, from `RADIO_RX` arriving to the alert drawn:

| Step | Budget |
| --- | --- |
| ingest: deframe, decrypt, commit with `synchronous = FULL`, publish | 30 ms |
| Broker hop | 5 ms |
| state: record, alert, change row, commit | 30 ms |
| Commit hint and API read of `changes` | 10 ms |
| WebSocket send and dashboard render | 100 ms |
| **Total** | **175 ms** |

The radio plan's figures put a direct SOS on air for about 72 ms and a relayed one at about 0.6 s, so the Pi and browser use well under a tenth of the 3 s and 6 s targets.
Phase 8 turns the budget into a test: from a frame written to the virtual serial port to the WebSocket frame, the 95th percentile must stay under 250 ms on the Pi 5.

### Operator message

1. The dashboard sends `POST /api/v1/messages` with a `client_ref`.
2. The API sends the submission to the outbox over the MQTT request topic and waits up to 3 s.
3. The outbox creates the message, one delivery per recipient with its `cmd_id`, and their change rows in one transaction, then replies.
4. The API returns 201 with the deliveries and `seq`; the dashboard clears the draft once it has applied that `seq`.
5. The outbox publishes one `fl/v1/down/command/{dev}` per recipient, 300 ms apart (D4).
6. ingest checks the delivery, commits a downlink counter, sends the `COMMAND`, and publishes the `TX_RESULT`, which the outbox records as an attempt.
7. The tracker's `COMMAND_ACK` reaches the outbox through ingest; a matching `(dev_id, key_ver, cmd_id)` marks the delivery acknowledged, and the change reaches the dashboard.
8. Without a match after 8 attempts, the delivery becomes `unconfirmed`.

If the outbox does not reply within 3 s, the API returns 503, nothing was created, and the draft stays in the browser for the operator to resend.

### Geofence edit

1. The dashboard sends `PUT /api/v1/geofences/{id}` with the new shape or name.
2. The API saves the new version and its change row, returns them, and publishes `fl/v1/notify/geofences`.
3. state recomputes membership for that fence from each tracker's current marker position and saves it without raising alerts, because the proposal says edits establish membership.
4. Later valid position updates are compared with that membership and raise entry or exit alerts when it changes.

## 12. How the decisions meet the proposal

| Proposal behavior or goal | Decisions | How |
| --- | --- | --- |
| Services own their state transitions | P0 | One writer per table, enforced by an SQLite authorizer |
| SQLite stores what the dashboard reads and what the outbox resumes from | P0, P2 | Every table the API and outbox rely on is in one durable database |
| Pushes happen only after the corresponding commit | P0, P3 | Change rows commit with the data; the API forwards only committed rows |
| Snapshot, live updates, and a new snapshot after reconnecting | P3 | `seq` on the snapshot, resume from `seq`, exact gap detection |
| Drafts stay in the browser; server-confirmed state after submission | P3 | Drafts are a separate store; writes are confirmed by applied `seq` |
| Only authorized downlinks are sent | P1, P5 | Broker ACL per service, record checks in ingest, operator sessions for every action |
| Ingest output is receive-timestamped | P1, P4 | `received_at_ms` from an RTC-backed clock |
| Team state, alerts, and command state are persisted and restored | P2 | All state in SQLite with `synchronous = FULL` |
| Trail and movement history | P2, P7 | Trails by `fix_time`, 30 days, mission archives |
| Leader uses a browser on a local network without coverage | P4, P6 | Pi access point, local DNS, offline basemap, no external requests |

| Success metric | Target | Decisions | How |
| --- | --- | --- | --- |
| Alert latency | Median under 3 s direct, under 6 s relayed | P0, P1, P3 | About 175 ms from frame to screen; commit hints instead of polling only |
| Position accuracy | Median error at most 5 m | P2, P4 | Coordinates stored without rounding; trail points carry GNSS time for matching against references |
| Packet delivery and relay effectiveness | At least 90% | P2, P7 | Every accepted transmission and every rejection is logged with link data and kept for the analysis |
| Man-down performance | At most 1 false alert | P2 | One alert per logical event; alerts cleared only by newer status |
| Meshtastic baseline | Side-by-side report | P7 | One archived database per field session |

## 13. Effect on the other Phase 1 plans

| Item in the other plans | Outcome here |
| --- | --- |
| Security plan, S3 step 7: ingest applies the logical-ID rules, then publishes | Refined: ingest publishes every authenticated urgent copy, and state applies S5 and requests the acknowledgment, as the S5 snippet in `state/events.py` already assumes |
| Security plan, S6 snippet: `received_at TEXT` | Refined to `received_at_ms INTEGER` under P2's conventions |
| Security plan, S6: positions ordered by `fix_time` | Extended: battery, flags, and motion mode are ordered by `(key_ver, counter)`, and urgent alerts clear only on a newer status |
| Security plan, S5: the recency rule assumes the Pi clock does not jump | Supported by the RTC in P4 |
| Radio plan, D1: command text at most 48 bytes | Narrowed to printable ASCII, so bytes equal characters; enforced by the API before the outbox sees it |
| Radio plan, D2: `HELLO` and `HEARTBEAT` | Stored in `gateway_status` and shown on the dashboard |
| Radio plan, D4: communications-loss threshold | Exposed in the snapshot `config` so the dashboard and state use the same numbers |

The RTC backup battery in P4 is the only addition to the hardware list.
No packet, frame, or timing value in the other plans changes.

## 14. How the decisions will be validated

These checks implement the Phase 1 tests listed in [`plan.md`](plan.md) for the "Pi and browser" milestones, and seed the later phases.

| Decision | Phase 1 check | Later checks |
| --- | --- | --- |
| P0 | Review that every table in `schema.sql` has exactly one owner in the ownership table | Phase 8: a test runs each service's write paths and confirms the authorizer denies writes to tables it does not own |
| P1 | Every example payload validates against its schema, and invalid examples fail; the ACL file grants each user only the topics in the table | Phase 8: broker started from the committed configuration; each user is refused topics outside its ACL |
| P2 | `schema.sql` applies to an empty database; sample rows insert; a second alert for the same event, a delivery for an unknown device, and an invalid `kind` are rejected | Phase 8: migrating from every earlier version matches `schema.sql` exactly |
| P3 | The OpenAPI document and WebSocket schemas validate; `sync-cases.md` lists snapshot then changes, a gap, a duplicate, a stalled stream, reconnecting, and an expired `after_seq`, each with the expected client result | Phase 8: contract test comparing FastAPI's generated OpenAPI with `openapi.yaml`; Phase 9: client tests for every sync case |
| P4 | Review of the network procedure | Phase 10: dashboard reachable at `fireteam.lan` with no upstream connection; clock skew under 5 s after a cold boot offline |
| P5 | Review of the session and CSRF rules | Phase 8: unauthenticated requests and cross-origin writes refused; Phase 10: an unauthorized device refused |
| P6 | A sample extract loads in a browser with networking disabled | Phase 9: browser test with external network blocked makes no outside request |
| P7 | The storage estimate above, recorded in the decision | Phase 8: retention test with a fake clock |

## 15. Work breakdown

Each step is a separate PR on its own branch, following `.github/pull_request_template.md`.

1. Write decision records `0013` to `0020` in `docs/decisions/`.
2. Add the MQTT section to `protocol/spec.md` and the payload schemas with examples in `protocol/mqtt/`.
3. Write `protocol/storage/schema.sql`.
4. Write `protocol/api/openapi.yaml`, `protocol/api/live.schema.json`, and `protocol/api/sync-cases.md`.
5. Add the Pi-side values (retention, windows, heartbeat, timeouts, limits) to the protocol constants file.
6. Write `deploy/network/README.md` and `deploy/basemap/README.md`, including a test extract for the bench area.
7. Tick the four "Pi and browser" milestones in `docs/plan.md` in the PR that merges the last of these.

Steps 1 to 4 can proceed in parallel; step 5 waits for the constants file format agreed with the radio track.

## 16. Open questions

- Where will the field evaluation take place? This is undetermined.
  Until it is chosen, development and bench tests use a basemap extract of the bench area, and the field extract (and any imagery source) is prepared once the location is known.

### Resolved

- The leader uses a laptop, which sets the Phase 9 viewport tests to laptop screen sizes.
- Command text is printable ASCII only (`0x20` to `0x7E`), up to 48 characters; the dashboard converts typographic look-alikes and the API rejects anything else.
- The dashboard runs on one screen only: one operator session and one live connection at a time (P5), with no viewer role.
- Operators do not acknowledge or dismiss alerts; alerts follow the state service's rules only (P2).
- An `SOS` alert ends when the wearer holds the user button for 3 s, the same gesture that clears man-down (radio plan, D5); the resulting `STATUS` without `SOS_ACTIVE` clears the alert under P2's rule.
