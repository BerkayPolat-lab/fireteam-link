# Live synchronization cases

These cases define the expected behavior of the snapshot plus WebSocket synchronization model (decision 0016, plan P3).
The machine-readable copy is [`sync-cases.json`](sync-cases.json), with the same case IDs.
`commandpost/tests/protocol/test_live_sync.py` runs every case against the reference model in `commandpost/src/fireteam_link/protocol/live_sync.py`.
The dashboard's client tests in Phase 9 run the same JSON cases against `dashboard/src/api/live.ts`.
Messages follow [`live.schema.json`](live.schema.json).

## Rules

1. On every connect and reconnect, the client loads `GET /api/v1/snapshot`, opens `/live`, and subscribes with `after_seq` equal to the snapshot's `seq`.
2. The server replays every change with a higher `seq` from the change log, then streams new ones.
3. The client applies a change only if its `seq` is exactly one more than the last applied `seq`.
   An equal or older `seq` is ignored, and a jump triggers a resync.
4. A heartbeat whose `seq` is ahead of the last applied `seq` for two heartbeats in a row triggers a resync.
   A heartbeat that is not ahead resets that count.
5. No message for 25 s means the connection is dead.
   The client reconnects after 0.5 s, and the delay doubles on every further failure up to 5 s.
   The delay returns to 0.5 s once a live message arrives on a new connection.
6. If more than 500 committed changes are queued for a client, the server sends `resync` and closes.
   The count includes the replay at subscription time.
7. If `after_seq` is older than the oldest retained change, the server sends `resync` with the reason `after_seq_expired`.
   If `after_seq` is newer than the newest change, for example after a mission archive started a fresh database, the reason is `after_seq_ahead`.
8. Close code 4401 means there is no valid session, so the client shows the login screen and does not reconnect.
   Close code 4409 means a newer connection replaced this one, so the client shows that the dashboard is open elsewhere and does not reconnect.

A resync means the client loads a new snapshot at once, without a delay.
Between a resync or a lost connection and the next snapshot, the client ignores live messages.

## Result vocabulary

| Side | Result | Meaning |
| --- | --- | --- |
| Client | `loaded` | The snapshot replaced the store, and the client sends `subscribe` with its `seq` |
| Client | `applied` | The change was applied and the last applied `seq` advanced by one |
| Client | `ignored` | Nothing changed |
| Client | `ok` | A heartbeat or a quiet period was accepted without action |
| Client | `resync` | Load a new snapshot now |
| Client | `reconnect` | Wait the given delay, then load a new snapshot and reconnect |
| Client | `login` | Show the login screen; no automatic reconnect |
| Client | `replaced` | Show that the dashboard is open elsewhere; no automatic reconnect |
| Server | `replay` | The subscription is accepted, and the given number of changes is queued for replay |
| Server | `queued` | New changes were queued for the client |
| Server | `sent` | Queued changes were written to the socket |
| Server | `resync` | The server sends `resync` with a reason and closes |

## Cases

In the tables, `seq` is the client's last applied `seq` after the step.

### SC-01: Snapshot then updates

A fresh client loads a snapshot at `seq` 100 and then receives two consecutive changes and a heartbeat.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Snapshot at 100 with tracker 2 | `loaded`, subscribe after 100 | 100 |
| 2 | Change 101, tracker 2 | `applied` | 101 |
| 3 | Change 102, alert 7 | `applied` | 102 |
| 4 | Heartbeat at 102 | `ok` | 102 |

The store ends with the newest tracker 2 state and alert 7.

### SC-02: A missed update (gap)

A synced client at 100 applies change 101 and then receives change 103, so change 102 was missed.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Change 101, tracker 2 | `applied` | 101 |
| 2 | Change 103, alert 7 | `resync` | 101 |
| 3 | Change 102 arriving late | `ignored`, because the client awaits a snapshot | 101 |
| 4 | Snapshot at 103 | `loaded`, subscribe after 103 | 103 |
| 5 | Change 104, tracker 2 | `applied` | 104 |

The store ends with the content of the snapshot at 103 plus change 104.

### SC-03: A duplicate update

A synced client at 100 receives change 101 twice and then an older change.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Change 101, tracker 2 | `applied` | 101 |
| 2 | Change 101 again | `ignored` | 101 |
| 3 | Change 100 | `ignored` | 101 |
| 4 | Change 102, tracker 2 | `applied` | 102 |

Because every change carries the full entity state, the duplicate could not have corrupted the store even if it had been applied.

### SC-04: A stalled stream

A synced client at 100 receives heartbeats announcing 101 while change 101 never arrives.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Heartbeat at 100 | `ok` | 100 |
| 2 | Heartbeat at 101 | `ok`, first heartbeat ahead | 100 |
| 3 | Heartbeat at 101 | `resync`, second heartbeat ahead in a row | 100 |
| 4 | Snapshot at 101 | `loaded`, subscribe after 101 | 101 |
| 5 | Heartbeat at 101 | `ok` | 101 |

### SC-05: A heartbeat ahead once

A heartbeat can run ahead of a change that is still in flight, and that alone must not cause a resync.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Heartbeat at 101 | `ok`, first heartbeat ahead | 100 |
| 2 | Change 101 | `applied` | 101 |
| 3 | Heartbeat at 101 | `ok`, the count resets | 101 |
| 4 | Heartbeat at 102 | `ok`, first heartbeat ahead again | 101 |

### SC-06: Reconnecting

A synced client hears nothing for 25 s, reconnects, and resumes from a new snapshot.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | 24,999 ms of silence | `ok` | 100 |
| 2 | Heartbeat at 100 | `ok`, the dead timer restarts | 100 |
| 3 | 25,000 ms of silence | `reconnect` after 500 ms | 100 |
| 4 | Change 101 on the dead connection | `ignored` | 100 |
| 5 | Snapshot at 104 | `loaded`, subscribe after 104 | 104 |
| 6 | Change 105 | `applied` | 105 |

### SC-07: Reconnect backoff

The reconnect delay starts at 0.5 s, doubles on every failure up to 5 s, and returns to 0.5 s once a live message arrives.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Connection closed with code 1006 | `reconnect` after 500 ms | 100 |
| 2 | Connect failed | `reconnect` after 1,000 ms | 100 |
| 3 | Connect failed | `reconnect` after 2,000 ms | 100 |
| 4 | Connect failed | `reconnect` after 4,000 ms | 100 |
| 5 | Connect failed | `reconnect` after 5,000 ms | 100 |
| 6 | Connect failed | `reconnect` after 5,000 ms | 100 |
| 7 | Snapshot at 100 | `loaded`, subscribe after 100 | 100 |
| 8 | Connection closed with code 1006 before any message | `reconnect` after 5,000 ms | 100 |
| 9 | Snapshot at 100 | `loaded`, subscribe after 100 | 100 |
| 10 | Heartbeat at 100 | `ok`, the backoff resets | 100 |
| 11 | Connection closed with code 1001 | `reconnect` after 500 ms | 100 |

### SC-08: Expired `after_seq` on the server

The oldest retained change is 5000 and the newest is 5200.
Each subscribe starts a new connection.

| Step | Input | Result | Queued |
| --- | --- | --- | --- |
| 1 | Subscribe after 4000 | `resync` with `after_seq_expired` | 0 |
| 2 | Subscribe after 4998 | `resync` with `after_seq_expired`, because change 4999 is gone | 0 |
| 3 | Subscribe after 4999 | `replay` of changes 5000 to 5200 | 201 |
| 4 | Subscribe after 5200 | `replay` of nothing | 0 |

### SC-09: Expired `after_seq` on the client

A client that was away for longer than the change retention receives `resync` and reloads.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | `resync` with `after_seq_expired` | `resync` | 4000 |
| 2 | Server closes with code 1000 | `ignored`, because a snapshot is already being loaded | 4000 |
| 3 | Snapshot at 5200 | `loaded`, subscribe after 5200 | 5200 |
| 4 | Change 5201 | `applied` | 5201 |

### SC-10: Server-side lag over 500 changes

The newest change is 1000 when the client subscribes, and the client then reads slower than changes are committed.

| Step | Input | Result | Queued |
| --- | --- | --- | --- |
| 1 | Subscribe after 1000 | `replay` | 0 |
| 2 | 300 changes committed | `queued` | 300 |
| 3 | 100 changes sent | `sent` | 200 |
| 4 | 300 changes committed | `queued`, exactly at the limit | 500 |
| 5 | 1 change committed | `resync` with `lagging`, and the server closes | 0 |
| 6 | Subscribe after 1101 on a new connection | `replay` | 500 |
| 7 | Subscribe after 1100 on a new connection | `resync` with `lagging` | 0 |

### SC-11: A delete change

A synced client at 200 receives deletes for geofence 4.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Change 201, delete geofence 4 | `applied`, geofence 4 removed | 201 |
| 2 | Change 202, delete geofence 4 again | `applied`, nothing left to remove | 202 |
| 3 | Change 202 as an upsert | `ignored` | 202 |

Alert 7 keeps its reference to the deleted geofence, because geofences are soft-deleted on the server.

### SC-12: Replaced by a newer connection

A synced client is closed with code 4409.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Connection closed with code 4409 | `replaced` | 100 |
| 2 | 60,000 ms of silence | `ok`, no reconnect | 100 |

### SC-13: Session missing or expired

A synced client is closed with code 4401.

| Step | Input | Result | `seq` |
| --- | --- | --- | --- |
| 1 | Connection closed with code 4401 | `login` | 100 |

### SC-14: `after_seq` ahead of the server

After a mission archive the server starts a fresh database whose newest change is 50, while the client still holds 18234.

| Step | Input | Result | Queued |
| --- | --- | --- | --- |
| 1 | Subscribe after 18234 | `resync` with `after_seq_ahead` | 0 |
| 2 | Subscribe after 50 | `replay` of nothing | 0 |
