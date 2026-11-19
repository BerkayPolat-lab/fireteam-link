# 0011: Logical message IDs

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 8 (S5)](../phase1-security-ordering-plan.md#8-s5-logical-message-ids)
- **Answers:** the `docs/plan.md` milestone "Define the logical message ID scheme for urgent events and command deliveries" (not a separate proposal item; it supports "replay window" and "per-device key provisioning")

## Context

The proposal requires retries to keep a stable logical ID while remaining new transmissions for relays, effects to apply once per logical ID, and duplicates of a recorded or accepted message to be acknowledged again.
Only a matching acknowledgment from the addressed tracker may advance a command, and an SOS must never wait for flash.
The radio plan reserved a 16-bit `event_id` and `cmd_id` in the encrypted bodies ([0002](0002-packet-layout.md)).

## Decision

**Urgent events** ([spec 4.6](../../protocol/spec.md#46-logical-message-ids)).

- Each tracker allocates `event_id` for `SOS` and `MAN_DOWN` from one sequence per `key_ver`, from 1 to 65535, wrapping to 1.
- IDs are reserved in blocks of 16 in NVS and refilled in the background when fewer than 4 remain; a failed write never delays an event.
- Every retry repeats `event_id` and `event_type` with a new `counter`.
- The Pi records an event once per `(dev_id, key_ver, event_id)`.
  A copy is a retry if the previous copy arrived less than 10 minutes (600,000 ms) earlier, otherwise a new event, so a reused ID after a wrap becomes a new alert.
- The Pi answers every authenticated copy, new or retry, with an `EVENT_ACK`; a tracker stops retrying only on an authenticated `EVENT_ACK` matching both `event_id` and `event_type`.

**Commands.**

- The outbox allocates `cmd_id` per recipient and `key_ver`, starting at 1, stored in SQLite; every attempt repeats it with a new downlink counter.
- The tracker keeps a 64-entry window over accepted `cmd_id` values, persisted in NVS.
  A new ID is shown and acknowledged with result 0; a repeat is acknowledged with result 1 (`DUPLICATE`) and not shown again.
- The outbox marks a delivery acknowledged only for an authenticated `COMMAND_ACK` from the addressed tracker with the matching `cmd_id`.

## Alternatives considered

| Aspect | Persistent 16-bit IDs with blocks (chosen) | 32-bit ID equal to the first attempt's counter |
| --- | --- | --- |
| Packet layout | Unchanged | Five types grow by 2 bytes |
| Extra persistent state | One small block mark | None |
| Uniqueness | Per key, with a recency rule for the wrap | For the life of the key |
| Readability in logs | Small numbers per tracker | Large numbers that jump |

| Aspect | Recency rule for urgent retries (chosen) | Every known ID is a retry forever |
| --- | --- | --- |
| Reused ID after a wrap or storage fault | A new alert after 10 minutes | Suppressed for good; a real SOS could be lost |
| Dependence on the Pi clock | No large jumps during a deployment ([0017](0017-network-and-time.md)) | None |

## Consequences

- Retries of one fall never become extra alerts, so the false-alert count reflects the detector, not the radio.
- A tracker whose first acknowledgment was lost stops retrying after the next exchange.
- An outsider cannot forge an `EVENT_ACK` to silence an SOS, because it is encrypted under that tracker's key.
- A tracker needs re-provisioning after 65,535 commands under one key.

## Departures

- A `cmd_id` below the tracker's 64-entry window is acknowledged as `DUPLICATE` and not shown, which the plan left unstated; showing it could repeat a message the wearer already saw.
- The plan said the outbox warns "well before" running out; the threshold is fixed at fewer than 1,024 `cmd_id` values left for a device and `key_ver`.
- The Pi stores `first_counter` and `last_counter` for each event, so a clearing `STATUS` can be checked against the newest copy ([0015](0015-sqlite-schema.md)).

## Verified by

- Phase 1: `commandpost/tests/protocol/test_counters.py::test_event_ids_never_repeat_under_power_cuts`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_event_id_take_never_waits_for_flash_even_when_storage_fails`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_event_ids_wrap_to_one`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_event_id_block_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_recency_rule_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_command_window_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_outbox_allocation_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_outbox_warns_before_command_ids_run_out`
- Phase 1: vectors in `protocol/test-vectors/ids.json`.
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 6 bench: with the Pi's `EVENT_ACK` suppressed for a few retries, one alert and one acknowledgment per received copy.
- Phase 7 bench: a repeated `COMMAND` is acknowledged with result 1 and shown once.
