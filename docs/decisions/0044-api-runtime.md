# 0044: API runtime and retained change sequence

- **Status:** Accepted
- **Date:** 2026-12-01
- **Plan:** [Phase 8](../plan.md#phase-8-bus-storage-and-api)
- **Answers:** "API runtime conformance, geofence area validation and sequence retention"

## Context

Phase 8 turns the existing HTTP and live contracts into the civilian course demonstration's API.
The service must read consistent snapshots and committed changes while other owners write the same WAL database.
Purging the entire change log must not reset its sequence or cause a reconnect to miss updates.
The authoritative contract already defines routes, display shapes and access control.

## Decision

- Run API database work and password hashing on one dedicated worker.
  Read every snapshot and message submission result in one explicit read transaction.
  Read change rows in sequence order from SQLite, using MQTT notifications only as wake-up hints.
  Poll every 500 ms if a hint is lost, and use the existing live server model for the 500-change replay limit and resync reasons.
- Use the committed AUTOINCREMENT high-water mark in `sqlite_sequence` as the current change sequence.
  This survives a completely purged log and is used by snapshots, reconnect validation and outbox submission replays.
- Serialize login attempts, hash passphrases with the decided scrypt parameters, and store only hashed session tokens.
  A new login revokes the previous session, and live connections check session validity while streaming.
  New live connections replace older ones with code 4409.
  Wrong origins are refused before accepting the WebSocket; missing sessions are accepted and closed with 4401.
- Match browser origins against an explicit configuration list, without trusting proxy headers.
  Serve the decided security headers and RFC 9457 errors.
  Provision operator credentials through an interactive prompt, exclusive file creation, mode 0600 and fsync.
- Enforce the published single-byte-range header format for tile requests, using 422 for invalid headers and 416 for unsatisfiable ranges.
  Handle positive resource IDs beyond SQLite's integer range as unbounded history cursors or nonexistent resources, rather than returning a database error.
- Validate closed, simple, one-ring WGS 84 polygons with Shapely.
  Calculate square-metre area using a spherical cylindrical equal-area projection with radius 6,371,008.8 m.
  Reject polygons crossing the antimeridian rather than interpreting their longitude discontinuity as a large fence.
- Package a generated JSON copy of `protocol/api/openapi.yaml` with the service.
  The application exposes this contract through its `openapi()` method, disables public framework docs routes, and tests the actual registered routes and response bodies against it.
  `tools/ci/generate_api_contract.py --check` rejects drift in CI.
  The runtime needs no YAML parser or source checkout.
- Keep trail deletion with the state owner, using the existing 30-day cutoff in GNSS sample time and bounded batches.
  The standalone purger drains expired batches; Phase 6 must schedule the helper hourly.
  The API purges only its own expired sessions and the 24-hour change log, never another service's tables.

## Alternatives considered

Using `max(seq)` from retained rows loses the high-water mark when all rows expire.
Sending bus bodies to the browser creates a second source of truth and can expose a view inconsistent with the database.
Framework-generated schemas differ from the agreed contract's component names and WebSocket documentation.
The checked packaged contract preserves the existing interface while independent behavior tests validate its implementation.

## Consequences

The service runs and tests without hardware, and wheels include the complete API contract.
Missed notifications delay visibility by at most the fallback polling interval under normal load.
An unknown submission outcome is retried with the same client reference as decided in 0043.
The full Phase 8 gate still requires the Phase 6 state engine, which is not implemented by this API work.

## Departures

The original documents did not choose a polygon area projection or specify the antimeridian case.
The packaged authoritative contract replaces automatic schema generation, with runtime route and response conformance tests.
The storage schema and version stay unchanged; the sequence fix uses SQLite's existing durable metadata.
The tile operation now lists 422 for malformed headers, matching the API's existing common validation-error behavior.

## Verified by

- `commandpost/tests/api/test_storage.py::test_snapshot_remains_at_one_wal_commit_during_a_concurrent_write`
- `commandpost/tests/api/test_storage.py::test_retention_is_batched_and_change_high_water_mark_survives_empty_log`
- `commandpost/tests/api/test_live.py::test_uncommitted_changes_and_rollback_never_reach_websocket`
- `commandpost/tests/api/test_http.py::test_served_contract_matches_authoritative_document_and_registered_routes`
- `commandpost/tests/api/test_http.py::test_invalid_geofences_are_refused`
- `commandpost/tests/api/test_integration.py::test_http_live_stream_and_fake_trackers_round_trip_over_mosquitto`
- CI runs the full Python suite, the explicit Phase 8 selection and the packaged contract check.
