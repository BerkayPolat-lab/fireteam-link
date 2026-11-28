# 0036: One radio owner with a priority transmit queue

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T5](../phase3-tracker-firmware-plan.md#t5-one-radio-owner-with-a-priority-transmit-queue)
- **Answers:** "How status reports, urgent events, acknowledgments, and relays share one half-duplex radio"

## Context

The SX1262 is half duplex, any tracker may need to relay or receive an acknowledgment at any time, and an SOS must never wait behind routine traffic ([decision 0005](0005-retry-timing.md), [spec section 8](../../protocol/spec.md#8-timing)).

## Decision

- The radio task in `firmware/tracker/main/app.c` is the only caller of `fl_radio`.
  Between transmissions it waits in receive on the DIO1 interrupt (`fl_radio_receive`) and posts each packet to the app task.
- The core's transmit queue has four classes, highest first: urgent (`SOS`, `MAN_DOWN`), acknowledgments (`COMMAND_ACK`), relayed packets, and `STATUS`.
  `fl_core_next_tx` returns the highest-class packet that is due, and only one is in flight at a time.
- `fl_radio_send` runs channel activity detection with up to 3 retries after a random 50 to 150 ms wait.
  A busy channel comes back as `FL_TX_DONE_BUSY`; the core counts the attempt as skipped and keeps its schedule.
- A queued urgent attempt is dropped when its matching `EVENT_ACK` arrives first.
- Deadlines use the monotonic `esp_timer` clock, and random waits use `esp_random()` mapped onto their range as in [spec section 1](../../protocol/spec.md#1-conventions).
- Phase 2 bench packets (`mode load` and `echo`) are sent only when no protocol packet is waiting, so the Phase 2 smoke test still runs on this firmware.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Each task transmits its own packets | Receive, transmit, and channel activity detection would interleave on a half-duplex radio |
| First-in, first-out queue | An SOS could wait behind status reports and relays |

## Consequences

- An SOS is sent on the first pass after the hold, ahead of anything queued.
- A busy channel costs one attempt, never a shifted schedule.

## Departures

None.

## Verified by

- Phase 3: `p3_sos.c::test_sos_transmits_on_the_first_pass_after_the_hold`, `test_a_queued_attempt_is_dropped_when_its_ack_arrives_first`, and `test_busy_channel_skips_an_attempt_without_shifting_the_schedule`
- Phase 3: `p3_cadence.c::test_busy_channel_skips_without_shifting_the_schedule`
- Phase 3: `p3_relay.c::test_own_urgent_traffic_goes_before_queued_relays` and `test_at_most_6_relays_wait_in_the_queue`
- CI: the Firmware host tests job.
- Phase 3 gate: the SOS, man-down, and command steps of `tools/bench/phase3_gate.py`, and `tools/bench/smoke.py --phase3` (P3-G2).
