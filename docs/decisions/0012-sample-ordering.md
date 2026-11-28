# 0012: Ordering of delayed position samples

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 9 (S6)](../phase1-security-ordering-plan.md#9-s6-ordering-of-delayed-position-samples)
- **Answers:** "how to order delayed position samples"

## Context

Relayed copies and retries arrive late and out of order, and `SOS` and `MAN_DOWN` carry the last valid fix, which may be older than the marker.
The proposal requires that fresh traffic refreshes last-seen, older fixes never replace newer ones, and a no-fix update keeps the last valid position.
The Pi may run offline with an imperfect clock.

## Decision

- Positions are ordered by `fix_time`, the GNSS sample time set by the tracker inside the encrypted body, never by arrival or counter ([spec 4.7](../../protocol/spec.md#47-sample-ordering)).
- The Pi applies these rules to every authenticated, fresh `STATUS`, `SOS`, and `MAN_DOWN`:

| Case | Marker | Trail | Geofences | Last-seen |
| --- | --- | --- | --- | --- |
| No sample (`fix_time` is 0) | Unchanged | Unchanged | Not evaluated | Refreshed |
| `fix_time` newer than the marker | Moves | Point added | Evaluated | Refreshed |
| `fix_time` equal to an existing sample | Unchanged | Unchanged | Not evaluated | Refreshed |
| `fix_time` older than the marker | Unchanged | Point inserted at its time | Not evaluated | Refreshed |

- Geofences are evaluated only when the marker moves forward, so a late sample never flips membership backwards.
- Trail points are keyed by `(dev_id, fix_time)`, so late samples land in order and repeats are ignored.
- The Pi's clock is used only for receive timestamps, last-seen, and communications loss, and is never compared with `fix_time`.
- The tracker sets `fix_time` only when the GNSS reports both a valid fix and a valid date and time.

## Alternatives considered

| Aspect | Order by GNSS `fix_time` (chosen) | Order by `counter` |
| --- | --- | --- |
| `SOS` carrying an older fix | Treated as older | Moves the marker backwards |
| Same fix reported twice | Detected by equal `fix_time` | Looks like two samples |
| Trail timestamps for the evaluation | Real measurement times | Need a separate time source |
| Dependence on GNSS time | Needs a valid GNSS date | None |

| Aspect | Late samples go to the trail (chosen) | Late samples are discarded |
| --- | --- | --- |
| Trail completeness after relay delays | Complete | Gaps |
| Geofence behavior | Unaffected | Unaffected |

## Consequences

- The marker always shows the newest measured fix, and every trail point can be matched by time to the evaluation's reference points.
- Non-position fields from the same packets need their own ordering rule, which [0015](0015-sqlite-schema.md) adds: battery, flags, and motion mode follow `(key_ver, counter)`, and urgent alerts clear only on a newer `STATUS`.

## Departures

- The "no fix" case is keyed on `fix_time = 0` rather than on `FIX_VALID`, because an `SOS` or `MAN_DOWN` may carry a valid last fix while `FIX_VALID` (the current GNSS state) is clear ([0002](0002-packet-layout.md)).
- The plan's `received_at TEXT` column is `received_at_ms INTEGER`, under the storage conventions of [0015](0015-sqlite-schema.md).

## Verified by

- Phase 1: `commandpost/tests/protocol/test_ordering.py::test_ordering_vector`
- Phase 1: `commandpost/tests/protocol/test_ordering.py::test_vectors_cover_every_case_in_the_plan_table`
- Phase 1: `commandpost/tests/protocol/test_ordering.py::test_classify_matches_the_s6_table`
- Phase 1: `commandpost/tests/protocol/test_ordering.py::test_comms_loss_thresholds_match_the_snapshot_config`
- Phase 1: vectors in `protocol/test-vectors/ordering.json` (`late_relayed_status`, `sos_with_older_fix`, `equal_sample_times`, `no_fix_update`, and the clearing cases).
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 6 bench: the state service passes `ordering.json`.
- Phase 12 bench: median position error against the reference points, matched by `fix_time`.
