# 0040: Relay enabled by provisioning

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T9](../phase3-tracker-firmware-plan.md#t9-relay-enabled-by-provisioning)
- **Answers:** "Which trackers relay, and how relaying is set without a separate firmware image"

## Context

Any tracker may be the one between an out-of-range teammate and the gateway ([decision 0010](0010-relay-metadata.md), [spec section 5](../../protocol/spec.md#5-relay-rules)).

## Decision

- Relaying is the per-device key `relay` (`u8`) in `fl_keys`, namespace `fl_id`, written at provisioning ([`deploy/provisioning/README.md`](../../deploy/provisioning/README.md)).
  A missing key means on, so every tracker relays unless provisioning turns it off; `STATUS` reports it in `RELAY_ENABLED`.
- The core runs the rules of spec section 5 on every packet not addressed to it, from the header only, through `fl_relay_check` in `firmware/common/`.
  An eligible packet waits a random 100 to 400 ms and joins the transmit queue in the relay class ([decision 0036](0036-radio-owner-and-priority-queue.md)).
- At most 6 relayed packets wait in the queue; more are dropped and logged as `relay_queue_full`.
- A tracker that is not provisioned, or whose stored state is unusable, relays nothing.

## Alternatives considered

| Option | Why not |
| --- | --- |
| A build option | Different images per tracker |
| Always on, with no setting | No way to take one device out of the relay set |

## Consequences

- One firmware image for every tracker, and the Pi learns from `STATUS` which trackers can carry relayed traffic.

## Departures

None.

## Verified by

- Phase 3: `p3_relay.c`, one test per rule, including `test_eligible_packet_is_relayed_once_with_only_hop_fields_changed`, `test_rate_limit_is_6_tokens_refilling_1_per_second`, `test_relay_off_relays_nothing`, and `test_not_provisioned_relays_nothing`
- Phase 3: `p3_status.c::test_moving_with_valid_fix_and_relay_enabled`
- CI: the Firmware host tests job.
- Phase 3 gate: the relay-only step of `tools/bench/phase3_gate.py`.
