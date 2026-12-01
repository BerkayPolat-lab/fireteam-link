# 0043: Outbox recovery and final acknowledgment window

- **Status:** Accepted
- **Date:** 2026-12-01
- **Plan:** [Phase 7](../plan.md#phase-7-command-outbox)
- **Answers:** "command delivery completion and crash recovery at the database/MQTT boundary"

## Context

The civilian course demonstration needs a durable message queue before hardware testing.
Decision 0005 defines eight attempts and seven retry waits, but no wait for the eighth reply.
SQLite commits and MQTT publication cannot participate in one atomic transaction.
An RPC reply can also be lost after the submission has committed.

## Decision

- Store each recipient's command ID, attempt count and next deadline in the existing schema.
  Allocate IDs and create all recipients in one transaction.
  Sort explicit recipient lists for
  idempotency; expand `all` once, at creation, to the enabled devices in ascending ID order.
- Commit each attempt before publication.
  Its request ID is `delivery-{id}-attempt-{n}`.
  After a restart, do not republish that attempt, even if its result is unknown.
  Wait until
  its persisted next deadline and use the next attempt.
  Overdue work sends at most one new
  attempt per recipient per scheduler iteration, without catching up missed intervals in a burst.
- Attempts 1 through 7 use decision 0005's pure jitter function.
  After attempt 8, allow a final
  30,000 ms acknowledgment window with the same ±20% jitter before marking it unconfirmed.
  This keeps the delivery live while ingest checks the eighth request and the tracker answers.
- Both acknowledgment results (accepted and duplicate) confirm delivery.
  Match device ID,
  key version and command ID, and require at least one recorded attempt.
  Ignore malformed
  traffic, acknowledgments from another topic/device, disabled devices and superseded keys.
  A late matching acknowledgment may change an unconfirmed delivery to acknowledged, without
  scheduling another send.
  Repeated acknowledgments and results do not create extra changes.
- Disabling or reprovisioning a device ends its pending deliveries as unconfirmed at their
  next deadline.
  Old commands are never silently moved to the replacement key.
- Persist attempt results by their full request/delivery/attempt/device/key/command identity.
  A successful gateway transmission changes pending to sent; only a tracker acknowledgment
  confirms delivery.
  A later transmission result cannot undo confirmation or exhaustion.
- Persist the full message and delivery display shapes with every visible transition, in
  the same transaction as the state.
  Publish commit hints only after commit.
  Hints may be lost.
- Submission replies use only the fixed API reply topic and echo MQTT correlation data.
  Repeating a client reference returns the current durable result, without allocating IDs or
  reevaluating the original `all` recipient set.
  A different body with that reference conflicts.
  An RPC timeout means the outcome is unknown; retry with the same reference to discover it.

## Alternatives considered

Marking unconfirmed before publishing attempt 8 makes ingest refuse it.
Marking it immediately
after publication races the reply.
A final bounded reply window permits the last attempt.
Republishing unknown attempts after restart can repeat a transmitted request; recording them
after publication can lose accounting.
A consumed attempt in the crash gap preserves bounded
retries and avoids a deliberate duplicate dispatch by the outbox.

## Consequences

A crash between commit and publication can consume an attempt without transmitting it.
Eight such crashes can leave a delivery unconfirmed.
There is no exactly-once guarantee across
MQTT and radio; QoS 1 can redeliver a request, and ingest may produce another transmission.
Fresh radio counters protect nonces and the tracker's command-ID window prevents redisplay.
The outbox requires no team-state service, hardware, schema migration or access to device keys.

## Departures

The final attempt's reply window and late-confirmation behavior fill omissions in the original
timing decision.
The HTTP description previously promised that an RPC timeout meant nothing
was created; that promise is impossible if a committed reply is lost.
The description now
requires retrying the same client reference, preserving the existing idempotency contract.

## Verified by

- `commandpost/tests/outbox/test_core.py::test_exhaustion_waits_for_last_ack_then_records_unconfirmed_once`
- `commandpost/tests/outbox/test_core.py::test_crash_after_attempt_commit_does_not_republish_it`
- `commandpost/tests/outbox/test_core.py::test_ack_after_attempt_commit_cancels_publication`
- `commandpost/tests/outbox/test_gate.py::test_ack_loss_offline_tracker_and_restart_over_fake_serial`
- `commandpost/tests/outbox/test_gate.py::test_same_mission_through_real_broker`
- CI runs `uv run pytest -m phase7` with Mosquitto required, and the full Python regression suite.
