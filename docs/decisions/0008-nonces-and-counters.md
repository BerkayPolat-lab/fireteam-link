# 0008: Nonces and counters across restarts

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 5 (S2)](../phase1-security-ordering-plan.md#5-s2-nonces-and-counters-across-restarts)
- **Answers:** "nonce and counter handling across restarts"

## Context

AES-GCM fails catastrophically if a nonce repeats under one key.
One key protects both directions of a tracker's traffic ([0007](0007-key-provisioning.md)), trackers lose power without warning, and the SOS path must never wait for flash.
The 4-byte header `counter` is already on air and authenticated ([0002](0002-packet-layout.md)).

## Decision

- **Nonce** ([spec 4.2](../../protocol/spec.md#42-nonce-and-aad)): 12 bytes rebuilt by the receiver and never sent: direction (`0x01` uplink, `0x02` downlink), `net_id`, `src`, `dst`, four zero bytes, then `counter` little-endian.
  The direction byte keeps the uplink and downlink counter spaces, which both start near 1, from producing the same nonce.
- **AAD**: the first 8 header bytes (`ver_type`, `net_id`, `src`, `dst`, `counter`).
- **Counters** ([spec 4.3](../../protocol/spec.md#43-counters)): each tracker keeps one 32-bit uplink counter for every packet it originates, including retries and acknowledgments; the Pi keeps one 32-bit downlink counter per tracker.
  Counters start at 1, increase by one per transmission, and never wrap; a counter at `0xFFFFFFFF` stops the sender until it is re-keyed.
- Relayed copies keep the original counter, nonce, and ciphertext.
- **Tracker persistence**: NVS holds a mark, the first counter not yet reserved.
  At boot the tracker writes a mark 256 higher and commits it before using the block.
  When fewer than 64 reserved values remain, the next block is reserved in the background, off the transmit path.
  After a crash the tracker resumes from the stored mark and skips the unused rest of the old block.
- The stored state records `key_ver`; if it differs from the provisioned one, the mark is reset to 1 first and the new `key_ver` is stored second, so a power cut between the two writes only repeats the reset.
- **Pi persistence**: the downlink counter is incremented in SQLite and committed with the send attempt, before the packet reaches the gateway, with `synchronous = FULL` ([0015](0015-sqlite-schema.md)).
- **Event IDs** run 1 to 65535 and wrap to 1 (0 is never used); their block marks advance in that same cycle ([0011](0011-logical-message-ids.md)).

## Alternatives considered

| Aspect | Counter-derived nonce (chosen) | Random 96-bit nonce sent in every packet |
| --- | --- | --- |
| Bytes on air | None extra | 12 more, about 15 ms more airtime per `STATUS` |
| Persistence | A counter mark in NVS | None for the nonce, but replay detection still needs a counter |
| Uniqueness | By construction | Probabilistic |
| Failure mode | Lost NVS state under the same key; prevented by tying state to `key_ver` and re-keying after an erase | None from stored state |

| Aspect | Blocks of 256 (chosen) | Write on every packet |
| --- | --- | --- |
| Flash writes per day at a 10 s cadence | About 35 | About 9,000 |
| Time on the transmit path | Almost never waits for flash | An NVS commit on every packet |
| Counter values lost per reboot | Up to 256 of 2^32 | None |

## Consequences

- An erased `nvs` partition under an unchanged key could repeat nonces, so any flash erase must be followed by re-provisioning with a new `key_ver`.
- The SOS path never waits for flash in normal operation, and hardware AES keeps sealing under a millisecond.
- A tracker that reboots often burns at most 256 counter values per boot, which is irrelevant against 2^32.

## Departures

- Event IDs are defined to wrap from 65535 to 1, never 0, and block marks advance in the same 1 to 65535 cycle; the plan's snippet implied this but did not state how the mark wraps.
- The background refill threshold is fixed at 64 remaining values (a quarter of a block), as the plan's "three quarters used" described.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_nonce_vector`
- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_nonce_vectors_cover_both_directions_and_counter_edges`
- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_directions_never_share_a_nonce`
- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_packet_vector_nonce_and_aad`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_power_cut_at_every_step_never_reuses_a_counter`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_power_cut_during_key_change_never_reuses_under_the_new_key`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_restart_skips_the_rest_of_the_block`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_flash_writes_once_per_block`
- Phase 1: `commandpost/tests/protocol/test_counters.py::test_counter_never_wraps`
- Phase 1: vectors in `protocol/test-vectors/nonces.json` and the `nonce_hex` of every packet in `packets.json`.
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 3 bench: the C counter module passes the same power-cut simulation on the host.
- Phase 5 bench: a downlink counter survives a Pi power cut between commit and send.
