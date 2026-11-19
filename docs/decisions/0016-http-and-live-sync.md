# 0016: HTTP routes and snapshot plus WebSocket synchronization

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 6 (P3)](../phase1-pi-browser-plan.md#6-p3-http-routes-and-snapshot-plus-websocket-synchronization)
- **Answers:** "HTTP routes", "snapshot and WebSocket synchronization"

## Context

FastAPI serves a team snapshot, accepts geofence edits and messages, and hands commands to the outbox.
The dashboard loads a snapshot, applies live updates, reacquires a snapshot after reconnecting, and shows server-confirmed state after a submission.
Pushes may happen only after the corresponding commit, which the change log guarantees ([0013](0013-service-architecture.md)).

## Decision

- **Routes** ([`protocol/api/openapi.yaml`](../../protocol/api/openapi.yaml), [spec section 12](../../protocol/spec.md#12-http-and-live-synchronization)): all under `/api/v1`, JSON, with RFC 9457 problem details for errors; every route except `POST /session` and `GET /health` needs the operator session ([0018](0018-operator-access.md)).

| Route | Purpose |
| --- | --- |
| `POST`, `GET`, `DELETE /session` | Log in, check, log out |
| `GET /health` | Service presence, gateway link, clock skew |
| `GET /snapshot` | Full current view with its `seq` |
| `GET /trackers/{dev_id}/trail` | Trail older than the snapshot window |
| `GET /alerts`, `GET /messages` | History, newest first |
| `POST /geofences`, `PUT` and `DELETE /geofences/{id}` | Geofence edits, each returning `seq` |
| `POST /messages` | Send to one or more trackers, idempotent by `client_ref` (409 on a changed body, 503 if the outbox does not answer in 3 s) |
| `WS /live` | Live changes; close codes 4401 (no session) and 4409 (replaced) |
| `GET /tiles/{name}.pmtiles` | Basemap with HTTP range support ([0019](0019-offline-basemap.md)) |

- **Validation**: a geofence is a one-ring GeoJSON `Polygon` with 4 to 200 positions, valid and simple, between 100 m² and 100 km²; message text is 1 to 48 characters of printable ASCII, and the API converts nothing.
- **Confirmation**: every write returns the `seq` of its change row, and the dashboard treats it as confirmed once it has applied that `seq`; drafts stay in a separate browser store.
- **Live protocol** ([`live.schema.json`](../../protocol/api/live.schema.json), [`sync-cases.md`](../../protocol/api/sync-cases.md)): the client sends `subscribe` with `after_seq`; the server sends `change` (full entity state), `heartbeat` every 10 s, `health`, and `resync`.
- **Rules**:
  1. On every connect, load the snapshot, then subscribe with `after_seq = snapshot.seq`; the server replays every later change, so nothing falls between the two.
  2. Apply a change only if its `seq` is exactly one more than the last; ignore older ones and resynchronize on a gap.
  3. Resynchronize after two heartbeats in a row ahead of the last applied `seq`.
  4. Treat 25 s of silence as a dead connection and reconnect after 0.5 s, doubling up to 5 s.
  5. The server sends `resync` and closes when a client is more than 500 changes behind, or when `after_seq` is outside the retained change log.
- "Last seen" is computed from the server clock offset at the last snapshot or heartbeat, so a wrong laptop clock does not matter.

## Alternatives considered

| Aspect | Snapshot plus resume from `seq` (chosen) | Snapshot, then live updates without sequence numbers |
| --- | --- | --- |
| Changes between snapshot and subscription | Replayed from the change log | Lost or applied twice |
| Detecting a missed update | Exact | Not possible |
| Server work | A small table read per connect | None |

| Aspect | Full entity state per change (chosen) | Field-level deltas |
| --- | --- | --- |
| Applying a change twice | Harmless | Can corrupt state |
| Message size | Under 1 KB | Smaller |
| Client logic | Replace by key | Per-field merge rules |

## Consequences

- The dashboard never shows a guess: every displayed write has come back through the live stream.
- A retried `POST /messages` after a dropped connection never sends the message twice.
- The change log must be retained long enough to bridge reconnects (24 h, [0020](0020-trail-retention.md)).

## Departures

- OpenAPI 3.1 cannot describe WebSocket messages, so `openapi.yaml` documents only the `/live` upgrade handshake and defers the messages to `live.schema.json`.
- `resync` carries a reason: `after_seq_expired` when `after_seq` is older than the oldest retained change, and `after_seq_ahead` when it is newer than the newest change, for example after a mission archive started a fresh database (case SC-14, not in the plan).
- The server's 500-change limit counts the replay sent at subscription time, and the reconnect delay returns to 0.5 s once a live message arrives on a new connection.
- `POST /messages` accepts 1 to 48 characters, although a `COMMAND` with no text is valid on the wire ([0002](0002-packet-layout.md)).

## Verified by

- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_openapi_document_is_valid`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_every_plan_route_exists_with_its_codes`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_errors_are_problem_details`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_writes_return_seq`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_request_bodies`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_snapshot_config_matches_constants`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_live_schema_is_valid`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_live_schema_accepts`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_live_schema_rejects`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_sync_cases_cover_required_cases`
- Phase 1: `commandpost/tests/protocol/test_api_contract.py::test_sync_case_messages_follow_live_schema`
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_sync_case`
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_apply_change_is_idempotent_by_full_state`
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_reconnect_delays`
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_dead_timer_counts_from_last_message`
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 8 bench: FastAPI's generated OpenAPI matches `openapi.yaml`.
- Phase 9 bench: the dashboard's client tests run every case in `sync-cases.json` against `dashboard/src/api/live.ts`.
