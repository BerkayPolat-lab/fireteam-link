# 0005: Retry, backoff, and jitter

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Radio and firmware plan, section 7 (D4)](../phase1-radio-firmware-plan.md#7-d4-retry-backoff-and-jitter)
- **Answers:** "retry and jitter values"

## Context

The proposal fixes status cadence (10 s moving, 60 s still, with jitter), immediate SOS, urgent retries with backoff until acknowledged, and relays that rebroadcast once with a seen cache and a hop limit of two.
Retries must keep their logical ID and stay eligible for relay as new transmissions.
The latency targets are a median under 3 s direct and under 6 s relayed.

## Decision

Values from [spec section 8](../../protocol/spec.md#8-timing), drawn uniformly from the hardware RNG on every node:

| Traffic | Initial send | Retry schedule | Jitter | Stop condition |
| --- | --- | --- | --- | --- |
| `STATUS`, moving | Every 10 s | None | ±10% | Never |
| `STATUS`, still | Every 60 s | None | ±10% | Never |
| `STATUS`, state change | On still to moving, and on SOS or man-down change | None | 0 to 500 ms | Not applicable |
| `SOS`, `MAN_DOWN` | Immediately, after CAD | Waits of 2, 4, 8, then 15 s repeating | ±25% of each wait | Matching `EVENT_ACK` |
| `COMMAND` | On submit, recipients 300 ms apart | Waits of 3, 6, 12, 24, then 30 s, at most 8 attempts | ±20% of each wait | Matching `COMMAND_ACK`, or unconfirmed |
| `EVENT_ACK`, `COMMAND_ACK` | Once per received copy | None | 0 to 200 ms | Not applicable |
| Relay rebroadcast | After a random wait, then CAD | None | 100 to 400 ms | Seen-cache hit or hop limit |

- Every attempt uses a new `counter` ([0008](0008-nonces-and-counters.md)), so retries are new transmissions for relay seen caches while `event_id` and `cmd_id` keep the logical identity ([0011](0011-logical-message-ids.md)).
- Every transmitter runs channel activity detection with up to 3 retries after a random 50 to 150 ms wait.
  If the channel stays busy, the gateway reports `CHANNEL_BUSY` and a tracker skips that attempt; its next scheduled transmission follows.
- A pending urgent attempt is dropped if its `EVENT_ACK` arrives while it waits for the channel.
- The communications-loss threshold is `3 × interval × 1.1 + 2 s`: 35 s moving and 200 s still.
- Wait functions are pure: the caller passes a 32-bit random word, which is mapped uniformly onto the range, so host tests use fixed words.

## Alternatives considered

| Aspect | Fixed random relay wait, endless urgent retries (chosen) | SNR-ordered relay with cancel-on-overhear, urgent retries stopped after 10 minutes |
| --- | --- | --- |
| Duplicate relays | At most two extra copies with three trackers | Fewer |
| Relay path quality | Random | Favors the relay that extends range most |
| Effort | Small; matches "rebroadcast once" literally | SNR mapping and cancel logic |
| Urgent delivery guarantee | Matches the proposal | Relies on status flags after 10 minutes |
| Channel use during a long outage | One 72 ms packet every 15 s | Lower after the time box |

## Consequences

The channel simulation `fireteam_link.protocol.channel_sim` checks the values end to end.
It runs 500 seeded trials with 10% independent link loss, all three trackers pressing SOS at once, and tracker 3 reachable only through relay tracker 2.
Latency runs from the start of the 1.5 s hold to the alert, including the Pi budget of 175 ms ([0013](0013-service-architecture.md)).

| Result at 10% link loss | Value | Target |
| --- | --- | --- |
| Direct median | About 1.86 s | Under 3 s |
| Relayed median | About 4.26 s | Under 6 s |
| SOS series that end with their `EVENT_ACK` | All | All |
| SOS attempts on air after the ACK | 0 | 0 |
| Command attempts to an unreachable tracker | 8 (2.25 min of waits plus jitter) | At most 8 |

- An out-of-range tracker keeps retrying its SOS every 15 s ± 25% until it returns, as the proposal requires.
- A wearer has about 2.25 min to come back into range before a command shows as unconfirmed.

## Departures

- The plan described the 8 command attempts as "about 2.5 min"; the waits after attempts 1 to 7 add up to 135 s (2.25 min) before jitter, so the plan was corrected.
- The plan did not say what happens when CAD finds the channel busy on every retry; this record makes the attempt skipped and reported (`CHANNEL_BUSY` on the gateway) rather than queued.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_wait_functions_cover_their_ranges`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_jitter_is_uniform_enough`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_channel_simulation_meets_latency_targets`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_command_retries_stop_at_the_limit`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_simulation_is_reproducible`
- Phase 1: `commandpost/tests/protocol/test_windows_ids_relay.py::test_relay_vector`
- Phase 1: `uv run python -m fireteam_link.protocol.channel_sim` prints the full report at 0%, 10%, and 20% link loss.
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 3 bench: host tests of `fl_next_urgent_wait_ms` with fixed random words.
- Phase 10 bench: measured SOS-to-ACK and SOS-to-dashboard time, direct and relayed.
