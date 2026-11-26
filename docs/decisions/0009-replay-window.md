# 0009: Replay window and duplicate detection

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 6 (S3)](../phase1-security-ordering-plan.md#6-s3-replay-window-and-duplicate-detection)
- **Answers:** "replay window"

## Context

The proposal requires that invalid or stale replay traffic produces no update, while a retry of a recorded urgent event can be acknowledged again.
Direct and relayed copies of one transmission both reach the gateway, and the relayed copy of transmission N can arrive after the direct copy of N+1.
A forged packet must never be able to move any state.

## Decision

- Duplicates are handled at two layers: the transmission layer by `(device, direction, counter)`, which drops copies and replays silently, and the application layer by logical ID ([0011](0011-logical-message-ids.md)), which acknowledges again without a new effect.
- **Window** ([spec 4.4](../../protocol/spec.md#44-replay-window)): per device and direction, the highest accepted counter and a 64-bit bitmap of the 64 counters at and below it, in the style of RFC 4303.
  A counter is new if it is above the highest, or inside the window and unmarked; duplicate if inside and marked; stale if it is 0 or 64 or more below the highest.
  A forward jump of 64 or more clears the bitmap.
- **Receive order** ([spec 3.4](../../protocol/spec.md#34-receive-order-and-reject-reasons)), so state changes only after authentication:
  1. Check structure.
  2. Check sender and direction.
  3. Pre-check the window without changing it.
  4. Decrypt and verify the tag.
  5. Mark the counter and persist the window.
  6. Validate body fields.
  7. Apply the logical-ID rules and publish with the receive timestamp.
- Only packets that pass step 5 refresh last-seen and communications-loss timing, so a replay cannot make a silent tracker look alive.
- **Persistence**: the Pi commits the window with every accepted packet; a tracker writes its downlink window to NVS on every accepted downlink, which is rare.
  After a restart on either side, packets recorded before it are still rejected.
  The window resets together with the counters when `key_ver` changes.

## Alternatives considered

| Aspect | 64-packet sliding window (chosen) | Strictly increasing counter |
| --- | --- | --- |
| Relayed copy arriving after a newer direct one | Accepted if not seen | Dropped, even if it is a distinct SOS retry |
| Duplicate copies | Dropped by the bitmap | Dropped |
| State per device and direction | 12 bytes | 4 bytes |
| Logic to test | Shift and bitmap edges | One comparison |

| Aspect | Authenticate before updating state (chosen) | Update the window before decrypting |
| --- | --- | --- |
| Forged packet with a huge counter | Rejected at the tag check; window unchanged | Pushes the window forward and makes real traffic look stale |
| Cost | One AES-GCM operation per new-looking packet | Saves that operation only on forgeries |

## Consequences

- Reordering of a few packets, the most that relays and retries produce, never drops a legitimate copy; 64 leaves a wide margin.
- Every distinct transmission is counted exactly once in delivery statistics, which the Meshtastic comparison relies on.
- Ingest writes to SQLite for every accepted packet, a few writes per second at most.

## Departures

- The plan's receive order is extended with explicit reject reasons for each step ([0002](0002-packet-layout.md)); duplicates and stale counters are reported as `duplicate` and `stale` at step 3.
- The tracker runs the same order for downlinks, with `src = 0x00`, `dst` its own ID, and a downlink type at step 2, which the plan stated only for the Pi.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_replay_vector`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_replay_vectors_cover_plan_cases`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_accept_refuses_values_that_are_not_new`
- Phase 1: vectors in `protocol/test-vectors/replay.json` (window edges, large forward jumps, the top of the counter space, and restore after restart).
- Phase 1: negative vectors in `protocol/test-vectors/packets.json` (changed AAD, body, or tag, wrong key, and an uplink nonce on a downlink).
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 5 bench: frames captured from `tools/fake-tracker` replayed through the gateway before and after a Pi restart change no state.
