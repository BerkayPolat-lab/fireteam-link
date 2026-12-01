# Fireteam Link Implementation Plan

This plan breaks the full system into phases, based on the [implementation proposal](Fireteam_Link_Implementation_Proposal.pdf).
Each checkbox is a broad milestone, not a prescribed design.
The owner of each area decides how to meet it and records significant choices in [`decisions/`](decisions/).
Each milestone lists the tests that prove it, and each phase ends with an isolated test suite and a gate that checks the whole phase, guards earlier phases against regressions, and confirms the code follows the recorded decisions.

## How to use this plan

- Do each milestone on a branch other than `main` and tick its box (`- [x]`) in the same PR that completes it.
- A milestone is complete when it is merged, tested where testing applies, and documented well enough for a teammate to use it.
- A milestone is not tested until every check in its **Test** line exists, passes, and runs in CI where practical.
- Every completed milestone documents how to run, build, and test it in its component `CLAUDE.md` (`firmware/`, `commandpost/`, or `dashboard/`), and CI covers it where practical.
- A phase is done only when every box in its gate section is ticked.
- If a milestone turns out to be wrong or incomplete, edit it in a PR rather than silently skipping it.
- Phases are ordered by dependency, but work inside different tracks (firmware, command post, dashboard) can run in parallel once Phase 1 is settled.

## Dependency overview

```
Phase 0  Setup
   │
Phase 1  Interface contracts ───────────────┬──────────────────────┐
   │                                        │                      │
Phase 2  Hardware bring-up            Phase 5  Pi ingest      Phase 9  Dashboard
   │                                        │                      │
Phase 3  Tracker firmware             Phase 6  Team state          │
Phase 4  Gateway firmware             Phase 7  Command outbox      │
   │                                  Phase 8  Bus, storage, API ──┘
   │                                        │
   └──────────────── Phase 10  End-to-end integration and deployment
                                            │
                                     Phase 11  Man-down tuning
                                            │
                                     Phase 12  Field evaluation
                                            │
                                     Phase 13  Wrap-up
```

## Testing strategy

### Test levels

| Level       | What it checks                                                                                                   | Where it lives                                                                         | Runs in CI |
| ----------- | ---------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------- | ---------- |
| Unit        | Pure logic: parsers, encoders, state machines, rules                                                             | `firmware/*/test/` (host build), `commandpost/tests/`, `dashboard/src/**/*.test.ts(x)` | Yes        |
| Contract    | Every implementation agrees with the spec and the shared test vectors                                            | Vector consumers in firmware, Python, and dashboard tests                              | Yes        |
| Integration | Several Pi services, the broker, and SQLite together, driven by `tools/fake-tracker/` over a virtual serial port | `commandpost/tests/integration/`                                                       | Yes        |
| Bench       | Real boards on a desk, scripted from the Pi where possible                                                       | Procedures in the component `CLAUDE.md`, scripts in `tools/bench/`                     | No         |
| Field       | Outdoor runs against the proposal's success metrics                                                              | Phase 12 procedures and `analysis/`                                                    | No         |

### Isolating tests by phase

- Every automated test belongs to the phase that introduced it, so one phase can be run on its own.
- Python tests carry a pytest marker per phase (`phase1` to `phase12`), registered in `commandpost/pyproject.toml`, and run with `uv run pytest -m phase<N>`.
- Firmware test suites are named with a phase prefix (`p2_`, `p3_`, `p4_`, `p11_`) so a test filter selects one phase, and logic is compiled for the host so it runs without a board.
- Dashboard unit tests belong to Phase 9, and browser end-to-end tests that need the full stack belong to Phase 10 and live in a separate directory with their own script.
- An isolated suite does not need hardware, a network connection, or another phase's running services.
  It replaces everything outside the phase with fakes, recorded fixtures, or the shared test vectors.
- Bench and field checks are labeled as such and are never part of an isolated suite.
- Each phase's isolated suite has one documented command in the matching component `CLAUDE.md`.

### Phase gates

Every phase from Phase 1 onward ends with a gate section.
A gate has four parts, and all four must pass before the phase is done.

1. **Full-phase test**: one scenario that exercises every milestone of the phase together, as close to real use as the phase allows.
2. **Regression**: the isolated suites of every phase that has already passed its gate still pass, together with the new one.
   In practice this is the complete CI run plus, when firmware changed, the bench smoke test defined in the Phase 2 gate.
3. **Decision conformance**: the code follows every decision record and spec section the phase implements.
4. **Gate report**: `docs/test-reports/phase-<N>.md` records the commit, the commands run, the results, any bench measurements, and any deviations with their follow-up.

### Decision conformance

- Every decision record in `docs/decisions/` ends with a **Verified by** section that names the tests or bench checks that prove it.
- Tests that verify a decision reference its number, for example a pytest marker `@pytest.mark.decision("0009")` or a firmware test named `test_d0009_replay_window_edges`, so a search lists them.
- A conformance check fails when an accepted decision that the phase implements has no verifying test.
- Values fixed by the spec (cadences, retry limits, window and block sizes, LoRa settings, hop limit, timeouts) come from one machine-readable source in `protocol/`, and a conformance test fails when a firmware or Python value differs from it.
- A change that intentionally departs from a decision updates or supersedes the decision record in the same PR, and the gate report says so.

---

## Phase 0: Team setup

- [x] Complete `CLAUDE.md` with build, run, test, and convention details.
- [x] Agree on branch, review, and commit conventions.
- [x] Set up the Python environment and tooling for `commandpost/` (dependency management, lint, format, pytest).
- [x] Set up the Node environment and tooling for `dashboard/` (Vite, lint, format, tests).
- [x] Add continuous integration that builds firmware, runs Python tests, and builds the dashboard.

## Phase 1: Interface contracts

This phase resolves the proposal's "Open decisions".
Every item here should produce a decision record and, where relevant, a spec in `protocol/`.
Phase 1 produces no product code, so its tests check the spec itself through a Python reference encoder and decoder, schemas, and calculations that later phases reuse.

### Radio and firmware

- [x] Define the packet layout for every message type (status, SOS, man-down, acknowledgment, command, and relay metadata).
  - **Test**: the reference encoder and decoder round-trip every message type with minimum, maximum, and typical field values.
    Every encoded packet fits the LoRa payload limit at the chosen settings.
    Negative vectors (truncated packet, unknown type, unsupported version, trailing bytes) are rejected with a named reason.
- [x] Define the serial framing between the gateway and the Pi.
  - **Test**: the reference framer round-trips frames of every length up to the maximum, including payloads that contain the delimiter or escape bytes.
    The reference deframer recovers from a corrupted checksum, garbage between frames, an oversize frame, and a frame split across many reads, and loses no valid frame that follows.
- [x] Choose LoRa settings (spreading factor, bandwidth, coding rate, power) within 915 MHz regulatory limits.
  - **Test**: a script computes the airtime of every message type at the chosen settings and fails if any exceeds the regulatory dwell limit recorded in the decision.
    It also shows the channel load of three trackers plus relay traffic at normal cadence stays within the budget recorded in the decision.
- [x] Choose retry, backoff, and jitter values for status reports, urgent events, and commands.
  - **Test**: a channel simulation with three trackers, one relay, and simultaneous SOS events shows the chosen values meet the latency targets (median SOS-to-dashboard under 3 s direct and under 6 s relayed) and that retries stop within the decided limit.
- [x] Decide the cancel input, how trackers present received messages, and man-down rearming behavior.
  - **Test**: the decision includes a state transition table for SOS, man-down countdown, cancel, and rearming, and review confirms every row is reachable and every state has an exit.
    Phase 3 turns each row into a firmware test case.

### Security and ordering

- [x] Define per-device key provisioning and identity.
  - **Test**: vectors use distinct keys per device, and a packet sealed with one device's key fails to open with another's.
    A CI secret scan fails if key material matching the provisioning file patterns is committed.
- [x] Record that flash and NVS encryption stay off on every board until Phase 12, and specify the field build that enables them on the trackers.
  - **Test**: a CI check fails if any development build configuration enables flash or NVS encryption, so no eFuse is burned before Phase 12.
    Review confirms the field build covers the key partition, re-provisioning, and how encrypted boards are reflashed.
- [x] Define nonce and counter handling, including persistence across restarts.
  - **Test**: nonce construction vectors cover both directions and counter edges.
    A reference simulation of counter reservation with a power cut at every step never reuses a nonce.
- [x] Define the replay window and duplicate detection rules.
  - **Test**: window vectors list counter sequences with the expected result (new, duplicate, or stale), covering the window edges, large forward jumps, and wrap.
- [x] Decide how relay metadata is protected while letting relays forward traffic.
  - **Test**: a vector proves that changing hop fields still authenticates, and vectors prove that changing any end-to-end field fails authentication.
- [x] Define the logical message ID scheme for urgent events and command deliveries.
  - **Test**: vectors cover retry recognition, ID wrap, block reservation across restarts, and the recency rule.
- [x] Decide how delayed or out-of-order position samples are ordered.
  - **Test**: an ordering table lists each case (late relayed status, urgent event carrying an older fix, equal sample times, no-fix update) with the expected position and trail result, as vectors Phase 6 consumes.

### Pi and browser

- [x] Define MQTT topics, payload formats, and delivery settings (QoS, retained messages).
  - **Test**: every payload has a JSON Schema, every example payload in the spec validates against it, and malformed examples fail.
- [x] Design the SQLite schema for team status, trails, alerts, geofences, and command state.
  - **Test**: the schema applies cleanly to an empty database, sample rows for every table insert, and rows that break a constraint (duplicate urgent event, delivery for an unknown tracker) are rejected.
- [x] Define HTTP routes and the snapshot plus WebSocket synchronization model.
  - **Test**: the OpenAPI document and the WebSocket message schemas validate, and written cases cover snapshot then updates, a missed update, a duplicate update, and reconnecting, each with the expected client result.
- [x] Choose local networking, operator access control, offline basemap source, and trail retention.
  - **Test**: a sample of the chosen basemap tiles loads in a browser with networking disabled, and a storage estimate shows the retention policy fits the Pi's storage over the expected mission length.

### Shared artifacts

- [x] Publish the protocol spec in `protocol/`.
  - **Test**: Markdown lint and a link check pass, and every message type, frame type, and MQTT topic in the spec has at least one vector or schema example.
- [x] Publish protocol constants in one machine-readable file that firmware, Python, and the conformance tests read or check against.
  - **Test**: the file validates against its own schema, and every constant named in the spec appears in it with the same value.
- [x] Generate shared test vectors in `protocol/test-vectors/` that both C and Python tests consume.
  - **Test**: regenerating the vectors from the reference encoder produces no diff, so the committed vectors and the reference cannot drift apart.

### Phase 1 isolated tests

- `uv run pytest -m phase1` runs the reference encoder, decoder, and framer tests, vector regeneration, schema validation, the airtime and channel simulations, and the counter and ID simulations.
- No firmware, services, or hardware are involved.

### Phase 1 gate

- [x] Full-phase test: a written trace follows one SOS from a tracker through a relay, the gateway, ingest, state, MQTT, the API, WebSocket, and the dashboard, then the acknowledgment back to the tracker, citing the spec section and vector for every step, with no gaps.
- [x] Regression: CI is green.
- [x] Decision conformance: every open decision in the proposal maps to an accepted decision record, each record has a **Verified by** section, and any departure from the proposal is stated with a reason.
- [x] Gate report written to `docs/test-reports/phase-1.md`.

## Phase 2: Hardware bring-up

The trackers run from the JLJLUP 3.7 V LiPo pack the team already has ([Amazon listing](https://www.amazon.com/dp/B0FR8XSXX6?th=1)), instead of the 10,000 mAh power bank the proposal first assumed.
That the pack works with the Wireless Tracker V2 is an assumption, so this phase tests it before any tracker firmware is built on it.
If a battery milestone fails, the proposal's battery hardware and the battery-life metric are updated in a PR, and the battery may be removed from the system entirely.

- [ ] Tracker reads GNSS NMEA and reports fix validity, position, and speed.
  - **Test**: host tests feed recorded NMEA sentences to the parser, covering a valid fix, no fix, a checksum failure, a truncated sentence, and unknown sentence types.
    Bench: outdoors, the tracker reports a fix within the time recorded in the decision and a position within 10 m of a phone reference, and indoors it reports no fix instead of a stale position.
- [ ] Tracker reads acceleration and rotation from the MPU-6050.
  - **Test**: host tests check raw-to-unit conversion at the chosen ranges.
    Bench: at rest the acceleration magnitude reads 1 g within 0.1 g and rotation reads near zero, turning the board 90° on each axis changes the expected axis with the expected sign, and a disconnected sensor reports an error instead of hanging.
- [ ] The team's LiPo pack connects to the tracker, charges from USB, and powers the tracker without USB.
  - **Test**: bench: before the first connection, a multimeter confirms the pack's plug fits the tracker's battery connector, or a short adapter is made, and that the polarity matches the board's markings.
    The pack then charges to full from the tracker's USB port, and the tracker boots and transmits a LoRa packet on battery alone.
- [ ] Tracker reads battery level.
  - **Test**: host tests check the voltage-to-percentage mapping at its edges.
    Bench: readings match a multimeter within 0.05 V at three supply voltages and on the LiPo pack.
- [ ] A tracker runs at least 12 hours on one full charge of the LiPo pack at normal update rates.
  - **Test**: bench: the bring-up firmware applies the expected field load (GNSS on, continuous LoRa receive for relaying, a packet every 10 s, and the display waking as in the radio and firmware plan) from full charge until the tracker stops, using the last logged packet as the result, on two trackers.
    The average current under the same load is measured too, so the runtime can be re-estimated whenever later firmware changes the load.
- [ ] Tracker reads SOS and cancel inputs and drives the buzzer.
  - **Test**: host tests feed synthetic edge sequences (bounce, long press, both buttons together) to the debounce logic.
    Bench: 20 presses of each input register exactly 20 events, and each buzzer pattern is audible and distinct.
- [ ] Tracker and gateway exchange raw LoRa packets point to point.
  - **Test**: bench: 100 packets each way at the Phase 1 settings arrive at 99% or better across a room, with RSSI and SNR logged, and a configuration dump read back from the radio matches the decided settings.
- [ ] Gateway forwards received frames to a Pi over USB serial and transmits frames received from it.
  - **Test**: host tests run the gateway framer against the Phase 1 framing vectors.
    Bench: a Pi script sends 1000 frames, including maximum-length frames, and receives every one back over the air, and unplugging and replugging USB resumes forwarding without a reset.
- [ ] Document wiring and pin assignments for the tracker build.
  - **Test**: review confirms every pin in the document matches the firmware pin configuration, and a teammate who did not do the original wiring builds a working tracker from the document alone.

### Phase 2 isolated tests

- Firmware host tests with the `p2_` prefix: NMEA parser, IMU conversion, battery mapping, debounce, and framer.
- Bench checks are run separately with the scripts in `tools/bench/` and recorded in the gate report.

### Phase 2 gate

- [ ] Full-phase test: one tracker, powered from the LiPo pack, runs all peripherals at once for 30 minutes (GNSS, IMU at its target rate, battery, buttons, buzzer, and a LoRa packet every 10 s to the gateway, which forwards to the Pi) with no resets, no watchdog triggers, no bus errors, and stable free heap.
- [ ] Define the bench smoke test: a scripted 5 minute version of the full-phase test that later gates reuse whenever firmware changes.
- [ ] Battery assumption: both battery milestones pass, or the proposal and the battery-life metric are updated before Phase 3 starts.
- [ ] Regression: the Phase 1 suite passes and CI is green.
- [ ] Decision conformance: the radio configuration dump matches the LoRa decision, the framer passes every Phase 1 framing vector, and firmware pins match the wiring document.
- [ ] Gate report written to `docs/test-reports/phase-2.md`.

## Phase 3: Tracker firmware

All host tests in this phase replace the radio, clock, GNSS, IMU, buttons, and storage with fakes, so timing is exact and repeatable.

- [ ] Shared protocol and AES-GCM code in `firmware/common/` passes the shared test vectors.
  - **Test**: host tests consume every packet, framing, crypto, nonce, replay window, and message ID vector in `protocol/test-vectors/`.
    The crypto vectors also run on the board to prove the hardware AES path gives identical results.
- [ ] Tracker sends encrypted status reports with identity, fix, position, speed, battery, motion mode, and status flags.
  - **Test**: host tests check that a given tracker state encodes to the matching vector, including no-fix and low-battery states.
    Bench: the Phase 1 reference decoder on the Pi opens every captured packet and the fields match the tracker's own log.
- [ ] Report cadence follows motion mode (10 s moving, 60 s still) with random jitter.
  - **Test**: host tests with a fake clock check both intervals, mode switching in both directions, and that jitter stays inside the decided bounds and is not constant.
    Bench: a 30 minute log shows interval distributions that match the decision.
- [x] SOS sends immediately and retries with backoff until acknowledged.
  - **Test**: host tests check that SOS transmits on the first scheduler pass after the press, that retry times match the decided backoff, that only an acknowledgment with the matching ID stops retries, and that an acknowledgment with another ID or from another device is ignored.
- [ ] Man-down detector implements impact, orientation change, and 30 s of stillness, followed by a 15 s buzzer countdown.
  - **Test**: host tests replay synthetic and recorded IMU traces: impact alone, impact with orientation change but movement afterward, and the full sequence.
    Boundary cases check stillness just under and just over 30 s and the countdown just under and just over 15 s.
- [x] Cancel during the countdown resumes monitoring, and expiry sends a man-down event that retries until acknowledged.
  - **Test**: host tests implement every row of the Phase 1 state transition table, including cancel at the start and end of the countdown, rearming after cancel, SOS pressed during a countdown, and the 3 s hold clearing an active SOS or man-down alarm.
- [x] Tracker accepts each addressed command once, acknowledges repeat attempts, and presents the message to the wearer.
  - **Test**: host tests check that a repeated command is acknowledged every time but presented once, that a command for another tracker is not presented, and that a forged or replayed command is ignored.
- [x] Relay rebroadcasts eligible traffic once in both directions using a seen cache and a hop limit of two, preserving origin and destination.
  - **Test**: host tests cover every eligibility rule: a packet seen before is dropped, a packet at the hop limit is dropped, the tracker's own packets are not relayed, origin and destination stay unchanged, and the rate limit holds under a flood.
- [ ] Counters and other security state survive restarts as specified in Phase 1.
  - **Test**: host tests simulate a power cut at every step of counter and ID reservation and check that no value is reused.
    Bench: 20 reboots during live traffic, after which the Pi reference decoder accepts every new packet and sees no reused counter.
- [ ] Tracker writes local logs suitable for the evaluation in Phase 12.
  - **Test**: host tests check the log format, and the Phase 12 analysis loader parses a bench log without errors.
- [x] Firmware unit tests cover the man-down state machine, relay rules, and packet encoding.
  - **Test**: CI runs every `p3_` host test on each pull request.

### Phase 3 isolated tests

- Firmware host tests with the `p3_` prefix, using fakes for every peripheral and the shared vectors as the only external input.
- The on-board crypto vector run is a bench check.

### Phase 3 gate

- [ ] Full-phase test: three trackers and the gateway run for one hour while a Pi script decodes every packet with the Phase 1 reference decoder and checks cadence, counter monotonicity, and status fields.
      During the run, scripted steps trigger SOS, man-down with cancel, man-down to expiry, a command to each tracker, and relayed traffic from a tracker forced out of direct range, and each produces the expected packets and acknowledgments.
      Replaying a captured packet causes no reaction on any tracker.
- [ ] Regression: Phase 1 and Phase 2 suites pass, CI is green, and the bench smoke test passes on the Phase 3 firmware.
- [ ] Decision conformance: the constants conformance test passes for tracker firmware, and every decision-tagged test for the radio, nonce, replay, relay, and message ID decisions passes.
- [ ] Gate report written to `docs/test-reports/phase-3.md`.

## Phase 4: Gateway firmware

- [ ] Gateway bridges LoRa and USB serial in both directions using the agreed framing.
  - **Test**: host tests run the bridge against the framing vectors in both directions.
    Bench: 1000 frames each way pass through, and forwarded bytes are identical to the bytes received over the air.
- [ ] Gateway handles malformed frames, buffer limits, and serial reconnects without crashing.
  - **Test**: host fuzz tests feed random bytes, oversize frames, and truncated frames to the deframer and check it never crashes and always resynchronizes.
    Bench: 10 minutes of garbage at full serial speed, followed by valid frames that all get through, and 20 USB unplug and replug cycles with no reset, with dropped frames counted rather than silently lost.
- [ ] Gateway reports link-level diagnostics (for example RSSI and SNR) useful for evaluation.
  - **Test**: host tests check diagnostics appear in every forwarded frame in the spec format.
    Bench: RSSI is higher near the gateway than across the building.

### Phase 4 isolated tests

- Firmware host tests with the `p4_` prefix.
- Bench checks are driven by a Pi script using the Phase 1 reference encoder, so they need no tracker firmware beyond the Phase 2 raw sender.

### Phase 4 gate

- [ ] Full-phase test: a four hour soak with a Phase 3 tracker, the gateway, and a Pi capture script, with garbage injected and USB reconnected at intervals, ends with zero gateway resets, every valid frame forwarded, and diagnostics on every frame.
- [ ] Regression: Phase 1 to Phase 3 suites pass, CI is green, and the bench smoke test passes on both boards.
- [ ] Decision conformance: the gateway never decrypts or changes end-to-end fields, its framing matches the spec vectors, its LoRa configuration dump matches the decision, and the constants conformance test passes for gateway firmware.
- [ ] Gate report written to `docs/test-reports/phase-4.md`.

## Phase 5: Pi ingest

Ingest tests use a virtual serial port pair, `tools/fake-tracker/`, a broker test fixture, and a temporary database, so they need no hardware.

- [ ] Ingest reads gateway frames over serial and recovers from disconnects.
  - **Test**: integration tests write frames to a virtual serial port in single bytes, whole frames, and bursts, close and reopen the port mid-frame, and check every complete frame is read once.
- [ ] Ingest authenticates and decrypts packets and rejects unknown senders and invalid message types.
  - **Test**: every negative vector (changed header byte, changed body, changed tag, wrong key, wrong direction, unknown sender, invalid type, disabled device) is rejected with a logged reason and publishes nothing.
- [ ] Ingest tracks counters and duplicate IDs so invalid or stale replay traffic produces no update.
  - **Test**: window vectors run through ingest, and replaying captured traffic before and after an ingest restart publishes nothing new.
- [ ] Ingest re-acknowledges recognized retries of already recorded urgent events.
  - **Test**: five copies of one SOS produce five acknowledgments and one published event.
- [ ] Ingest publishes validated, receive-timestamped telemetry, urgent events, and command acknowledgments on the bus.
  - **Test**: a subscriber validates every published message against the Phase 1 schemas and checks topic, QoS, retain flag, and receive timestamps.
- [ ] Ingest encodes and sends authorized downlinks (commands and urgent-event acknowledgments) over serial.
  - **Test**: encoded downlinks match the vectors byte for byte, and a downlink request from a source the decision does not authorize is refused.
- [ ] `tools/fake-tracker/` can drive ingest without hardware.
  - **Test**: fake-tracker output matches the shared vectors, and it can simulate several trackers, relayed traffic, retries, replays, and tampering on demand.
- [ ] Tests cover decryption, validation, replay rejection, and downlink encoding using the shared test vectors.
  - **Test**: CI runs `uv run pytest -m phase5` on each pull request.

### Phase 5 isolated tests

- `uv run pytest -m phase5`, using the virtual serial port, fake-tracker, the broker fixture, and a temporary database.

### Phase 5 gate

- [ ] Full-phase test: fake-tracker drives three trackers and a relay through the virtual serial port for a 30 minute accelerated mission with injected tampering, replays, unknown senders, serial disconnects, and an ingest restart, and a subscriber confirms every valid message is published once and nothing invalid leaks.
- [ ] Full-phase bench check: a real tracker and gateway feed ingest for 15 minutes, and every frame in the gateway log is either published or rejected with a logged reason.
- [ ] Regression: Phase 1 to Phase 4 suites pass and CI is green.
- [ ] Decision conformance: every decision-tagged test for key provisioning, nonces, replay, relay metadata, and message IDs passes, published messages match the MQTT decision, and the constants conformance test passes for the Python package.
- [ ] Gate report written to `docs/test-reports/phase-5.md`.

## Phase 6: Team state and alert engine

State tests feed schema-valid bus messages, recorded from Phase 5, into the state service with a fake clock and a temporary database.

- [ ] Fresh traffic refreshes last-seen, and accepted status updates battery and motion mode.
  - **Test**: any accepted message updates last-seen, a status message updates battery and motion mode, and a rejected message changes nothing.
- [ ] Valid fixes update position and append trail points, without older fixes replacing newer ones.
  - **Test**: every row of the Phase 1 ordering table passes, including a late relayed status and an urgent event carrying an older fix.
- [ ] No-fix updates preserve the last valid map position.
  - **Test**: a no-fix status after a valid fix keeps the position and updates the fix state and last-seen.
- [ ] Each SOS and man-down event is recorded once and triggers an acknowledgment request.
  - **Test**: repeated copies of one event produce one alert, every copy produces an acknowledgment request, and a new event after ID wrap is recorded as new.
- [ ] Communications loss is raised after three missed intervals at the last reported cadence, allowing for jitter, and cleared by fresh traffic.
  - **Test**: with a fake clock, the alert is not raised just inside the threshold and is raised just outside it, at both the 10 s and 60 s cadences, across a cadence change, and fresh traffic clears it once.
- [ ] Geofences are evaluated on valid position updates, and entry or exit is recorded when membership changes.
  - **Test**: positions inside, outside, and on the boundary of convex and concave fences give the decided results, and no-fix updates never change membership.
- [ ] The first valid position and geofence edits establish membership without raising spurious alerts.
  - **Test**: the first fix inside a fence, a new fence drawn around a tracker, and an edited fence produce no entry or exit alert.
- [ ] State is persisted and restored correctly after a service restart.
  - **Test**: a snapshot taken before a restart equals the snapshot after it, and a process killed mid-transaction restores the last committed state.
- [ ] pytest covers every rule and state transition above.
  - **Test**: CI runs `uv run pytest -m phase6`, and coverage reports every rule branch as covered.

### Phase 6 isolated tests

- `uv run pytest -m phase6`, fed by recorded message fixtures through a bus double, with no ingest process or broker.

### Phase 6 gate

- [ ] Full-phase test: a scripted two hour accelerated mission for three trackers that touches every rule produces an alert log identical to a reviewed golden file, and the same mission with restarts at random points ends in the same final state.
- [ ] Full-phase integration: the same mission runs through fake-tracker, the Phase 5 ingest, and the real broker, with the same result.
- [ ] Regression: Phase 1 to Phase 5 suites pass and CI is green.
- [ ] Decision conformance: every decision-tagged test for message IDs, position ordering, the communications loss rule, and geofence semantics passes, and stored rows match the decided schema.
- [ ] Gate report written to `docs/test-reports/phase-6.md`.

## Phase 7: Command outbox

Outbox tests use a fake clock, a bus double that captures downlink requests, and a temporary database.

- [x] Each submitted message creates a delivery record per intended recipient.
  - **Test**: a message to three recipients creates three records, and an unknown or empty recipient list is rejected.
- [x] Send attempts are recorded and unacknowledged deliveries retry with backoff.
  - **Test**: with a fake clock, attempt times match the decided backoff and jitter bounds, and each attempt is recorded.
- [x] Only a matching acknowledgment from the addressed tracker marks its delivery as acknowledged.
  - **Test**: acknowledgments from the wrong tracker, with the wrong message ID, or with an old key version are ignored.
- [x] Exhausted retries record an unconfirmed delivery, and acknowledged recipients receive no further attempts.
  - **Test**: exhaustion produces exactly one unconfirmed result, and an acknowledgment that arrives between scheduling and sending cancels the send.
- [x] Outbox resumes pending deliveries after a restart.
  - **Test**: after a restart, pending deliveries keep their remaining attempts and next send times, and none is sent twice.
- [x] Tests cover retry, matching, exhaustion, and restart behavior.
  - **Test**: CI runs `uv run pytest -m phase7`.

### Phase 7 isolated tests

- `uv run pytest -m phase7`, with no ingest, state service, or broker.

### Phase 7 gate

- [ ] Full-phase test: the outbox, Phase 5 ingest, and fake-tracker run with acknowledgment loss of 0%, 50%, and 100% and one tracker offline, with a restart mid-run, and every delivery ends in the expected state.
- [ ] Regression: Phase 1 to Phase 6 suites pass and CI is green.
- [ ] Decision conformance: every decision-tagged test for command retry values, command message IDs, and delivery semantics passes.
- [ ] Gate report written to `docs/test-reports/phase-7.md`.

## Phase 8: Bus, storage, and API

- [ ] Mosquitto is configured in `deploy/mosquitto/` according to the Phase 1 decisions.
  - **Test**: a test starts Mosquitto with the committed configuration and checks that each client can publish and subscribe only where the decision allows, and that QoS and retained messages behave as decided.
- [ ] Storage layer implements the agreed schema with a migration approach.
  - **Test**: migrating an empty database and a database at every earlier schema version with fixture data reaches the latest schema with no data loss, and the result matches the decided schema exactly.
- [ ] FastAPI serves a team snapshot.
  - **Test**: after a seeded scenario, the snapshot matches the state service and validates against the OpenAPI document.
- [ ] FastAPI accepts geofence changes and message submissions and hands commands to the outbox.
  - **Test**: valid requests succeed and reach the state service or outbox, invalid requests (including message text outside printable ASCII) return validation errors, and requests without operator access are refused as decided.
- [ ] WebSockets push state changes only after the corresponding commit.
  - **Test**: no update is sent before its commit, a failed transaction sends nothing, sequence numbers strictly increase, and a client that applies the snapshot and then every update ends with a state equal to a fresh snapshot.
- [ ] Trail retention policy is enforced.
  - **Test**: with a fake clock, trail points older than the policy are removed, and current positions, alerts, and command records are not.
- [ ] API tests cover snapshots, operator actions, and live update ordering.
  - **Test**: CI runs `uv run pytest -m phase8`.

### Phase 8 isolated tests

- `uv run pytest -m phase8`, using the FastAPI test client, a temporary database, and a broker started from the committed configuration.

### Phase 8 gate

- [ ] Full-phase test: the full Pi stack (Mosquitto, ingest, state, outbox, API) runs locally with fake-tracker, and a scripted HTTP and WebSocket client converges with the snapshot after random disconnects, round-trips geofence edits and messages to fake-tracker and back, and sees live updates within the latency budget recorded in the decision.
- [ ] Regression: Phase 1 to Phase 7 suites pass and CI is green.
- [ ] Decision conformance: contract tests confirm the routes and WebSocket messages match the OpenAPI document, the broker matches the MQTT decision, the schema matches the SQLite decision, and retention matches the decided policy.
- [ ] Gate report written to `docs/test-reports/phase-8.md`.

## Phase 9: Dashboard

Dashboard unit and component tests use a mock HTTP server and a fake WebSocket built from the Phase 1 schemas, so they need no Pi services.

- [ ] Dashboard loads the snapshot, applies live updates, and resynchronizes after reconnecting.
  - **Test**: component tests cover a clean load, an applied update, a sequence gap that triggers a fresh snapshot, a duplicate update that is ignored, and a reconnect.
- [ ] Map shows team markers and trails on an offline basemap.
  - **Test**: component tests check one marker and trail per tracker, and a browser test with external network blocked loads every tile from the local source and makes no outside request.
- [ ] Tracker status cards show position, fix, battery, motion mode, and last-seen.
  - **Test**: component tests cover no fix, low battery, stale last-seen, and communications loss.
- [ ] Alert feed shows SOS, man-down, communications-loss, and geofence alerts.
  - **Test**: component tests render each alert type, order them as decided, and show each event once when updates repeat.
- [ ] Operator can draw, edit, and delete geofences.
  - **Test**: browser tests draw, edit, and delete a fence, and an invalid shape is refused with a visible message.
- [ ] Operator can compose a message, select recipients, and see per-recipient delivery status.
  - **Test**: component tests walk each recipient through pending, sent, acknowledged, and unconfirmed.
    They also check that typographic look-alikes are converted to ASCII, that any other non-ASCII character blocks sending, and that the counter stops at 48 characters.
- [ ] Unsaved edits and message drafts stay local until submitted, then the UI shows server-confirmed state.
  - **Test**: a draft is never shown as server state, a confirmed change replaces the draft, and a server rejection keeps the draft and shows the error.
- [ ] Dashboard is usable on the leader's expected device and screen size.
  - **Test**: browser tests take screenshots at the decided viewport sizes and check that nothing overflows and controls meet minimum touch target size, followed by a manual check on the actual device.

### Phase 9 isolated tests

- `npm test` plus the browser tests against the mock server, with no Pi services running.

### Phase 9 gate

- [ ] Full-phase test: the production build runs against the real Phase 8 stack driven by fake-tracker, every view shows data that matches the API snapshot, and stopping and restarting the API mid-run recovers without a page reload and without console errors.
- [ ] Regression: Phase 1 to Phase 8 suites pass and CI is green.
- [ ] Decision conformance: contract tests confirm the dashboard uses only documented routes and WebSocket messages, tiles come only from the decided offline source, and access control behaves as decided.
- [ ] Gate report written to `docs/test-reports/phase-9.md`.

## Phase 10: End-to-end integration and deployment

- [ ] Pi services run under systemd from `deploy/systemd/` and start in the right order after boot.
  - **Test**: CI runs `systemd-analyze verify` on every unit.
    Bench: ten reboots of the Pi leave every service active, started in the decided order, with no failed units.
- [ ] Device key provisioning works from `deploy/provisioning/` without committing secrets.
  - **Test**: a tracker is provisioned from a clean checkout following only the documentation, the secret scan stays clean, re-provisioning with a new key version resets counters and IDs on both ends, and a disabled device is rejected by ingest.
- [ ] Local network and operator access work in the field without internet.
  - **Test**: with the Pi's upstream connection removed, the leader's device joins, loads the dashboard and basemap, and an unauthorized device is refused.
- [ ] `tools/gnss-replay/` feeds recorded tracks through the full pipeline for indoor testing.
  - **Test**: replaying a recorded track twice produces the same trail both times, and the trail matches the recorded points.
- [ ] Bench test with three trackers shows positions, trails, SOS, man-down, and messages end to end.
  - **Test**: a scripted checklist triggers each feature on each tracker and records the time from trigger to dashboard.
- [ ] Bench test confirms relay delivery when one tracker cannot reach the gateway directly.
  - **Test**: with one tracker shielded or attenuated, its status, SOS, and an incoming message all arrive through the relay, and the hop metadata shows the relay path.
- [ ] Bench test confirms recovery after restarting the gateway, each Pi service, and a tracker.
  - **Test**: each component is restarted during live traffic, after which no urgent event is lost, no alert is duplicated, and the dashboard matches a fresh snapshot.

### Phase 10 isolated tests

- `uv run pytest -m phase10` runs the gnss-replay pipeline test on the local stack with fake hardware, and the browser end-to-end tests run against that stack with their own script in `dashboard/`.
- CI runs the unit file verification.
- All other checks in this phase are bench checks.

### Phase 10 gate

- [ ] Full-phase test: a one hour dress rehearsal on a Pi built from the documentation alone, with three trackers, every feature triggered, relay forced, and every component restarted once, after which the Phase 12 analysis compares tracker logs with command-post records and finds no unexplained gap.
- [ ] Regression: every automated suite from Phase 1 to Phase 9 passes, CI is green, and the bench smoke test passes on the final firmware for both boards.
- [ ] Decision conformance: every **Verified by** item in every decision record is rerun on the integrated system and passes.
- [ ] Gate report written to `docs/test-reports/phase-10.md`.

## Phase 11: Man-down tuning

- [ ] Collect labeled motion data for falls and normal activities (sit, kneel, run, jump).
  - **Test**: a data check confirms every file has labels, the expected sample rate, and no gaps, that each class meets the minimum count, and that a held-out set from separate sessions is set aside before analysis.
- [ ] Analyze the data in `analysis/notebooks/` and choose detector thresholds.
  - **Test**: the notebook runs from top to bottom in a clean environment, and the chosen thresholds detect at least 90% of held-out falls with no more than one false alert per 40 held-out activities.
- [ ] Update firmware thresholds and confirm the detector on the bench.
  - **Test**: a host test replays the full labeled dataset through the firmware detector and matches the notebook's predictions exactly.
    Bench: 10 simulated falls on a mat and 20 normal activities give results in line with the held-out figures.

### Phase 11 isolated tests

- Firmware host tests with the `p11_` prefix, which replay the labeled dataset through the detector, plus `uv run pytest -m phase11` for the dataset checks.

### Phase 11 gate

- [ ] Full-phase test: a tracker running the tuned firmware passes the bench fall and activity protocol, and the man-down alert reaches the dashboard through the full stack.
- [ ] Regression: Phase 1 to Phase 10 suites pass, with Phase 3 man-down tests changed only where the new thresholds require it, and the bench smoke test passes.
- [ ] Decision conformance: the new thresholds are recorded in a decision record that supersedes the earlier values, and the constants conformance test passes against the updated constants.
- [ ] Gate report written to `docs/test-reports/phase-11.md`.

## Phase 12: Field evaluation

Each target below is itself a test.
Before any field session, its procedure, sample size, and pass criterion are written down, and the firmware and command-post commits are pinned.

- [ ] Enable flash and NVS encryption on the field trackers with the field build from Phase 1, then re-provision them.
  - **Test**: the eFuse summary of each field tracker shows flash encryption enabled, a raw read of the key partition shows no plaintext key, and the tracker boots, reads its key, passes the bench smoke test, and is accepted by ingest.
- [ ] Choose a fixed outdoor route with surveyed reference points.
  - **Test**: two independent surveys of each reference point agree within the accuracy needed for the position target.
- [ ] Position accuracy: median error ≤ 5 m against a phone GPS reference at 10 marked points.
  - **Test**: the analysis script computes the median error from tracker logs and reference positions.
- [ ] Packet delivery: ≥ 90% at 300 m line of sight on a walk-out test.
  - **Test**: delivery is computed from tracker send logs and command-post receive records.
- [ ] Alert latency: median SOS-to-dashboard time < 3 s direct and < 6 s relayed.
  - **Test**: latency is computed from synchronized tracker and command-post timestamps, with the clock offset method stated in the report.
- [ ] Man-down: ≥ 90% of 20 simulated falls detected and ≤ 1 false alert across 40 normal activities.
  - **Test**: results are scored against a written label sheet kept during the session.
- [ ] Relay effectiveness: ≥ 90% of packets delivered from a tracker beyond direct range.
  - **Test**: delivery is computed from tracker logs and hop metadata, and a check confirms the tracker really was beyond direct range.
- [ ] Battery life: ≥ 12 hours on the team's 3.7 V LiPo pack at normal update rates, first tested on the bench in [Phase 2](#phase-2-hardware-bring-up).
  - **Test**: a tracker runs from full charge until it stops, with the last logged packet time as the result.
- [ ] Meshtastic baseline: delivery and latency measured on the same boards and route.
  - **Test**: the same analysis script and route are used for both systems.
- [ ] Analysis compares tracker logs with command-post records and reports results against each target.
  - **Test**: the analysis code passes tests on synthetic logs with known answers.

### Phase 12 isolated tests

- `uv run pytest -m phase12` runs the analysis code against synthetic logs with known answers.

### Phase 12 gate

- [ ] Full-phase test: every target is reported with its sample size, result, and pass or fail, and every failure is explained.
- [ ] Regression: the Phase 10 dress rehearsal checklist and the bench smoke test pass on the pinned commits and the encrypted field trackers before each field session.
- [ ] Decision conformance: the evaluated firmware and command-post commits match the pinned commits, their constants match the spec, and every field tracker reports flash encryption enabled.
- [ ] Gate report written to `docs/test-reports/phase-12.md`.

## Phase 13: Wrap-up

- [ ] Final results and analysis are written up in `docs/`.
  - **Test**: every number in the write-up traces to a field log and analysis output in the repository.
- [ ] README and `CLAUDE.md` reflect the final system.
  - **Test**: every command in them runs successfully on a fresh clone.
- [ ] Setup instructions let a new teammate build, flash, deploy, and run the full system.
  - **Test**: a teammate who did not build the system follows the instructions alone and reaches a working dashboard with live trackers.
- [ ] Demo is prepared and rehearsed.
  - **Test**: a full rehearsal runs with at least one injected failure, such as a restarted service, and recovers as expected.

### Phase 13 gate

- [ ] Full-phase test: the demo runs end to end on the release commit.
- [ ] Regression: every automated suite passes, CI is green, and the bench smoke test passes on the release commit.
- [ ] Decision conformance: every decision record is accepted or superseded, and the decision conformance check finds no decision without a passing verifying test.
- [ ] Gate report written to `docs/test-reports/phase-13.md`.
