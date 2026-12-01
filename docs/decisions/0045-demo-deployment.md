# 0045: Dashboard and classroom demo deployment

- **Status:** Accepted
- **Date:** 2026-12-01
- **Plan:** [Phase 9](../plan.md#phase-9-dashboard) and [Phase 10](../plan.md#phase-10-end-to-end-integration-and-deployment)
- **Answers:** "how the dashboard and complete local demo run without hardware"

## Context

The dashboard needs the operator cookie, the offline tile archive, and a WebSocket on the API origin.
A reproducible classroom demo also needs live state and delivery records before the Pi and trackers are available.

## Decision

- Serve the built Vite app through the API's optional static mount.
  Keep the service on loopback by default.
  Only the deployed Pi unit listens on the access point's HTTP port.
- Use Leaflet and the repository's existing PMTiles renderer.
  Operators define a fence by clicking corners on the map and can redraw or undo points before submitting.
  The dashboard keeps drafts local until it has applied the committed sequence returned by the API.
- Require a fresh snapshot on reconnect or a sequence gap.
  Keep the last view visible during reconnection and mark it as reconnecting.
- Run an isolated Mosquitto and real API, state and outbox workers for indoor replay.
  Feed encrypted simulator packets through the existing framed ingest engine.
  Rebase the recorded times only on explicit request.
- Migrate version 1 SQLite databases to version 2 without changing existing alert IDs.
  Enforce one active alert per device, key version and event ID with a partial index.
  The current urgent-event row deduplicates copies within the retry window.
  Older, cleared alert rows remain when a logical ID wraps and is reused.
- Stage key updates with mode 0600 and verify the board MAC, development partition layout and written bytes before activating the key.
  Rerun the same command to resume an interrupted provisioning attempt.
  Restart ingest explicitly after a successful change.

## Alternatives considered

Serving the dashboard independently requires coordination of cookies, WebSocket routing, and origin configuration.
A server-side static mount keeps deployment on one origin.
A mocked dashboard demo cannot detect integration failures in the real workers, SQLite change log, or MQTT ACL.

## Consequences

The browser check exercises the production frontend, real local services and fake trackers with external requests blocked.
An automatic API restart can be verified without a page reload.
The physical Pi boot, Wi-Fi, provisioning, radio paths and dress rehearsal remain bench checks.

## Departures

The Phase 1 schema used a lifetime uniqueness constraint for alert event IDs.
The partial unique index replaces it to support wrapped IDs while preserving alert history.
The dashboard uses click-to-place and redraw controls without adding Leaflet.draw.

## Verified by

- `commandpost/tests/deployment/test_demo.py::test_version_one_migration_preserves_existing_rows`
- `commandpost/tests/state/test_core.py::test_urgent_retries_ack_and_event_id_reuse_preserves_history`
- `dashboard/checks/demo/demo.check.ts` exercises offline tiles, three trackers, alerts, geofences, acknowledged messages and API restart.
- `tools/ci/check_systemd.sh` verifies the Pi units on Linux CI.
