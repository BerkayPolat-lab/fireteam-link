# 0013: Command-post service architecture

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 3 (P0)](../phase1-pi-browser-plan.md#3-p0-command-post-service-architecture)
- **Answers:** supports "MQTT topics, payloads and delivery settings, SQLite schema, HTTP routes, and snapshot and WebSocket synchronization" (the structure the other Pi records build on)

## Context

The proposal names four Pi services (ingest, team state and alert engine, command outbox, API and storage), Mosquitto as the internal bus, and SQLite as the store.
Services must own their state transitions, and WebSockets may push a change only after it is committed.
The four Pi milestones all depend on how services share state and how a committed change reaches the browser.

## Decision

- **Separate services**: `ingest`, `state`, `outbox`, and `api`, each its own process and systemd unit (`python -m fireteam_link.<service>`), plus a one-shot `migrate` unit that runs before the others.
- **One database**: every service uses `/var/lib/fireteam-link/fireteam.db` in WAL mode, so the API reads one consistent snapshot across trackers, alerts, geofences, and deliveries.
- **One writer per table**: each table has exactly one owning service; others may read it.
  `fireteam_link.storage` enforces this with an SQLite authorizer that denies writes to tables the service does not own.

| Service | Owns |
| --- | --- |
| `ingest` | `devices`, `device_link_state`, `packets`, `rejections`, `gateway_status` |
| `state` | `trackers`, `trail_points`, `urgent_events`, `alerts`, `geofence_membership` |
| `outbox` | `messages`, `deliveries`, `delivery_attempts`, `cmd_ids` |
| `api` | `geofences`, `sessions` |
| every writer | Appends to `changes`; only `api` purges it |

- **Transactional change log**: every write the dashboard must see appends a `changes` row with a global `seq` and the entity's full new state in the same transaction ([spec section 11](../../protocol/spec.md#11-storage)).
  A change is visible to the API if and only if it is committed, which is the proposal's "push after commit" rule by construction.
- The API tails `changes` in `seq` order and forwards rows to WebSocket clients; writers publish a hint on `fl/v1/notify/commit` after each commit, and the API also polls every 500 ms.
  The API never forwards MQTT payloads to the browser.
- Each service runs one asyncio loop, one write connection on a dedicated worker thread, and paho-mqtt on its own thread handing messages to the loop.

## Alternatives considered

| Aspect | Shared database, one writer per table, change log (chosen) | Database per service, API builds a view from bus messages |
| --- | --- | --- |
| Consistent snapshot | One read transaction | A second copy of every service's state |
| Push after commit | Guaranteed by the change row | Depends on publish order and bus delivery |
| Order seen by the browser | Total order by `seq` | Per-topic only |
| Recovery after an API restart | Reread the database | Replay a bus that keeps no history |

| Aspect | Separate processes (chosen) | One process with an in-memory bus |
| --- | --- | --- |
| Matches the proposal's Mosquitto bus | Yes | No |
| A crash in one service | Restarted alone | Takes everything down |
| Least privilege | Only ingest reads the keystore | Every component can |

## Consequences

- The services share a schema, so a migration touches every service; `migrate` and `PRAGMA user_version` keep that orderly ([0015](0015-sqlite-schema.md)).
- The Pi and browser part of an SOS has a budget of 175 ms from `RADIO_RX` to the alert on screen: ingest 30 ms, broker 5 ms, state 30 ms, hint and read 10 ms, WebSocket and render 100 ms.
- A lost commit hint costs at most 500 ms, never a missed change.

## Departures

- `schema.sql` records each table's owner as a `-- owner: <service>` comment above the table, so the ownership table is checked against the schema rather than kept in a separate list.
- Service presence on `fl/v1/svc/{service}/online` is published as an object (`{"service": ..., "online": false}` as the last will) rather than a bare `false` ([0014](0014-mqtt-bus.md)).

## Verified by

- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_every_table_has_exactly_one_matching_owner_comment`
- Phase 1: `commandpost/tests/protocol/test_storage_schema.py::test_change_seq_is_never_reused`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_acl_downlink_publishers_are_exclusive`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_topics_match_plan_table`
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 8 bench: each service's write paths run, and the authorizer denies writes to tables the service does not own.
- Phase 8 bench: from a frame written to the virtual serial port to the WebSocket frame, the 95th percentile stays under 250 ms on the Pi 5.
- Phase 10 bench: services start in order under systemd, with `migrate` first.
