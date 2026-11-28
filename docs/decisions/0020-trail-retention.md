# 0020: Trail retention

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 10 (P7)](../phase1-pi-browser-plan.md#10-p7-trail-retention)
- **Answers:** "trail retention"

## Context

The proposal includes trail and movement history, and the evaluation compares tracker logs with command-post records per field session.
The Pi stores everything in one SQLite file on a microSD card or USB SSD ([0015](0015-sqlite-schema.md)), and the change log only has to bridge reconnects ([0016](0016-http-and-live-sync.md)).

## Decision

| Data | Kept for | Purged by |
| --- | --- | --- |
| `trail_points` | 30 days at full resolution | state, hourly, in batches of 1,000 rows |
| `packets`, `rejections` | 30 days | ingest, hourly |
| `changes` | 24 hours | api, hourly |
| `sessions` | Until expiry | api, hourly |
| Alerts, urgent events, messages, deliveries, attempts, geofences | Until the mission is archived | Never purged in place |

- Purges are not sent to the browser as changes; the dashboard trims trails to its own display window.
- **Display**: the snapshot carries the last 60 minutes of each trail, and the dashboard shows the last 30 minutes by default, with choices of 10 minutes, 1 hour, 6 hours, and everything retained; longer windows come from `GET /trackers/{dev_id}/trail`.
- **Mission archive**: an admin command stops the services, copies the database with `VACUUM INTO /var/lib/fireteam-link/archive/<date>-<name>.db`, starts a fresh database, and restarts the services.
  Each Phase 12 field session is archived this way, giving one clean command-post record per session.
- **Storage estimate**: at the highest cadence, three trackers produce 25,920 points a day.
  Measured on the reference schema, a trail point takes about 45 bytes and an accepted packet row about 99 bytes, so 30 days of trails take about 34 MB and trails plus packets about 107 MB.
  That is about 0.7% of a conservative 16 GB card.

## Alternatives considered

| Aspect | 30 days full resolution plus mission archive (chosen) | Keep only the last few hours |
| --- | --- | --- |
| After-action review and evaluation data | Complete | Lost unless exported in time |
| Database size | About 107 MB at most for trails and packets | Very small |
| Purge complexity | Hourly batch delete | Same |

## Consequences

- Retention is about keeping the database tidy, not about space.
- A client reconnecting after more than 24 hours, or after a mission archive, gets a `resync` and loads a fresh snapshot.
- The archive stops the services briefly, so it is run between field sessions, not during one.

## Departures

- The plan estimated about 100 bytes per trail row and "under 80 MB" for 30 days of trails; the measured figure is about 34 MB, and the estimate is extended to include the `packets` table, which shares the 30-day retention.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_retention_estimate.py::test_thirty_days_of_trails_fit` (writes `commandpost/.pytest-artifacts/retention-estimate.json`)
- Phase 1: `commandpost/tests/protocol/test_live_sync.py::test_server_rejects_inconsistent_retention`
- CI: the Command post job runs `uv run pytest --cov`, which includes the tests above.
- Phase 8 bench: a retention test with a fake clock purges exactly the rows past their limit.
- Phase 12 bench: one archived database per field session.
