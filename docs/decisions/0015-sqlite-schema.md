# 0015: SQLite schema

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 5 (P2)](../phase1-pi-browser-plan.md#5-p2-sqlite-schema)
- **Answers:** "SQLite schema"

## Context

SQLite stores team status, trails, alerts, geofences, and command state, which the dashboard reads and the outbox resumes from after a restart.
The security track needs replay windows and downlink counters to be durable before a packet reaches the gateway ([0008](0008-nonces-and-counters.md)), and the evaluation compares command-post records with tracker logs.

## Decision

- The reference schema is [`protocol/storage/schema.sql`](../../protocol/storage/schema.sql) for `user_version` 1 ([spec section 11](../../protocol/spec.md#11-storage)).
- **Conventions**: every table is `STRICT`; times are `INTEGER` milliseconds since the Unix epoch with an `_ms` suffix, while GNSS sample times stay in seconds as `fix_time`; coordinates are `INTEGER` `lat_e7` and `lon_e7` exactly as received.
- Every connection sets `journal_mode = WAL`, `synchronous = FULL`, `foreign_keys = ON`, and `busy_timeout = 5000`.
  `FULL` is required: with `NORMAL`, a power cut could roll back a downlink counter already used on air and repeat a GCM nonce.
- **Migrations**: numbered SQL files in `commandpost/src/fireteam_link/storage/migrations/`, tracked with `PRAGMA user_version` and applied only by the one-shot `migrate` unit; every other service refuses to run against an unexpected version.
- **Tables** are grouped by owner ([0013](0013-service-architecture.md)): ingest owns devices, link state, accepted packets, rejections, and gateway status; state owns trackers, trail points, urgent events, alerts, and geofence membership; outbox owns messages, deliveries, attempts, and `cmd_id` allocation; api owns geofences and sessions; every writer appends to `changes`.
- **Constraints carry the protocol rules**: `urgent_events` has one row per `(dev_id, key_ver, event_id)`; `alerts` has `UNIQUE (dev_id, key_ver, event_id)`; `trail_points` is keyed by `(dev_id, fix_time)`; `deliveries` is unique per `(message_id, dev_id)` and per `(dev_id, key_ver, cmd_id)` with at most 8 attempts; message text is 1 to 48 characters of printable ASCII.
- **Non-position fields** (battery, flags, motion mode) are applied only when `(key_ver, counter)` is newer than `trackers.last_counter`, because a late relayed `STATUS` must not overwrite newer values.
- **Clearing urgent alerts**: an `SOS` or `MAN_DOWN` alert clears only when a `STATUS` without the active flag arrives whose counter is newer than the event's newest copy (`urgent_events.last_counter`).
  A communications-loss alert clears on the next authenticated packet.
- Operators cannot acknowledge, dismiss, or clear alerts; geofence entry and exit alerts are events with `cleared_at_ms` equal to `raised_at_ms`.

## Alternatives considered

| Aspect | Integer units and millisecond epochs (chosen) | Floats and ISO 8601 text |
| --- | --- | --- |
| Loss between wire and storage | None | Rounding of coordinates |
| Comparisons and indexes | Integer compare | String compare, timezone mistakes possible |
| Reading by hand | Needs conversion | Readable |

| Aspect | Migrations by a one-shot unit (chosen) | Each service migrates on startup |
| --- | --- | --- |
| Two services migrating at once | Impossible | Possible after a reboot |
| A failed migration | Stops before any service runs | Services run against a half-migrated schema |

## Consequences

- A second alert for one logical event, a delivery for an unknown device, or an invalid alert kind is rejected by the database itself.
- The dashboard stays a pure view: no API route changes an alert.
- Phase 8 must keep the migrated schema identical to `schema.sql`.

## Departures

The plan gave an illustrative excerpt; `schema.sql` fixes these details:

- `device_link_state` stores the downlink `highest` and bitmap as well as `downlink_next`, and keeps 64-bit windows as signed 64-bit integers.
- `packets` also stores `freq_err_hz` and `gw_uptime_ms` from `RADIO_RX`, and `UNIQUE (dev_id, key_ver, counter)` next to the unique `msg_key`.
- `urgent_events` stores `first_counter`, `last_counter`, and the event's fix, so a clearing `STATUS` can be compared with the newest copy.
- `delivery_attempts` stores the bus `request_id`, the `outcome`, the downlink counter, and the raw `TX_RESULT` status.
- `sessions` stores the SHA-256 hash of the token with the client address and both expiry times.
- `rejections.reason` takes exactly the reject reasons of [spec 3.4](../../protocol/spec.md#34-receive-order-and-reject-reasons), so the log names the receive step that failed.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_schema_applies_to_empty_database`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_schema_applies_to_file_database_with_pragmas`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_header_lists_connection_pragmas`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_every_table_is_strict`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_times_use_ms_suffix`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_sample_rows_insert_into_every_table`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_rejection_reasons_are_the_spec_reasons`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_device_link_state_holds_full_64_bit_windows`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_constraint_violation_is_rejected`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_printable_ascii_text_is_accepted`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_change_seq_is_never_reused`
- Phase 1: `commandpost/tests/protocol/test_ordering.py::test_ordering_vector` (non-position ordering and alert clearing in `ordering.json`)
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 8 bench: migrating from every earlier version produces exactly `schema.sql`.
