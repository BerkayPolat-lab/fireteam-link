# Fireteam Link Implementation Plan

This plan breaks the full system into phases, based on the [implementation proposal](Fireteam_Link_Implementation_Proposal.pdf).
Each checkbox is a broad milestone, not a prescribed design.
The owner of each area decides how to meet it and records significant choices in [`decisions/`](decisions/).

## How to use this plan

- Do each milestone on a branch other than `main` and tick its box (`- [x]`) in the same PR that completes it.
- A milestone is complete when it is merged, tested where testing applies, and documented well enough for a teammate to use it.
- Every completed milestone documents how to run, build, and test it in its component `CLAUDE.md` (`firmware/`, `commandpost/`, or `dashboard/`), and CI covers it where practical.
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

---

## Phase 0: Team setup

- [ ] Complete `CLAUDE.md` with build, run, test, and convention details.
- [ ] Agree on branch, review, and commit conventions.
- [x] Set up the Python environment and tooling for `commandpost/` (dependency management, lint, format, pytest).
- [x] Set up the Node environment and tooling for `dashboard/` (Vite, lint, format, tests).
- [x] Add continuous integration that builds firmware, runs Python tests, and builds the dashboard.

## Phase 1: Interface contracts

This phase resolves the proposal's "Open decisions".
Every item here should produce a decision record and, where relevant, a spec in `protocol/`.

### Radio and firmware

- [ ] Define the packet layout for every message type (status, SOS, man-down, acknowledgment, command, and relay metadata).
- [ ] Define the serial framing between the gateway and the Pi.
- [ ] Choose LoRa settings (spreading factor, bandwidth, coding rate, power) within 915 MHz regulatory limits.
- [ ] Choose retry, backoff, and jitter values for status reports, urgent events, and commands.
- [ ] Decide the cancel input, how trackers present received messages, and man-down rearming behavior.

### Security and ordering

- [ ] Define per-device key provisioning and identity.
- [ ] Define nonce and counter handling, including persistence across restarts.
- [ ] Define the replay window and duplicate detection rules.
- [ ] Decide how relay metadata is protected while letting relays forward traffic.
- [ ] Define the logical message ID scheme for urgent events and command deliveries.
- [ ] Decide how delayed or out-of-order position samples are ordered.

### Pi and browser

- [ ] Define MQTT topics, payload formats, and delivery settings (QoS, retained messages).
- [ ] Design the SQLite schema for team status, trails, alerts, geofences, and command state.
- [ ] Define HTTP routes and the snapshot plus WebSocket synchronization model.
- [ ] Choose local networking, operator access control, offline basemap source, and trail retention.

### Shared artifacts

- [ ] Publish the protocol spec in `protocol/`.
- [ ] Generate shared test vectors in `protocol/test-vectors/` that both C++ and Python tests consume.

## Phase 2: Hardware bring-up

- [ ] Tracker reads GNSS NMEA and reports fix validity, position, and speed.
- [ ] Tracker reads acceleration and rotation from the MPU-6050.
- [ ] Tracker reads battery level.
- [ ] Tracker reads SOS and cancel inputs and drives the buzzer.
- [ ] Tracker and gateway exchange raw LoRa packets point to point.
- [ ] Gateway forwards received frames to a Pi over USB serial and transmits frames received from it.
- [ ] Document wiring and pin assignments for the tracker build.

## Phase 3: Tracker firmware

- [ ] Shared protocol and AES-GCM code in `firmware/common/` passes the shared test vectors.
- [ ] Tracker sends encrypted status reports with identity, fix, position, speed, battery, motion mode, and status flags.
- [ ] Report cadence follows motion mode (10 s moving, 60 s still) with random jitter.
- [ ] SOS sends immediately and retries with backoff until acknowledged.
- [ ] Man-down detector implements impact, orientation change, and 30 s of stillness, followed by a 15 s buzzer countdown.
- [ ] Cancel during the countdown resumes monitoring, and expiry sends a man-down event that retries until acknowledged.
- [ ] Tracker accepts each addressed command once, acknowledges repeat attempts, and presents the message to the wearer.
- [ ] Relay rebroadcasts eligible traffic once in both directions using a seen cache and a hop limit of two, preserving origin and destination.
- [ ] Counters and other security state survive restarts as specified in Phase 1.
- [ ] Tracker writes local logs suitable for the evaluation in Phase 12.
- [ ] Firmware unit tests cover the man-down state machine, relay rules, and packet encoding.

## Phase 4: Gateway firmware

- [ ] Gateway bridges LoRa and USB serial in both directions using the agreed framing.
- [ ] Gateway handles malformed frames, buffer limits, and serial reconnects without crashing.
- [ ] Gateway reports link-level diagnostics (for example RSSI and SNR) useful for evaluation.

## Phase 5: Pi ingest

- [ ] Ingest reads gateway frames over serial and recovers from disconnects.
- [ ] Ingest authenticates and decrypts packets and rejects unknown senders and invalid message types.
- [ ] Ingest tracks counters and duplicate IDs so invalid or stale replay traffic produces no update.
- [ ] Ingest re-acknowledges recognized retries of already recorded urgent events.
- [ ] Ingest publishes validated, receive-timestamped telemetry, urgent events, and command acknowledgments on the bus.
- [ ] Ingest encodes and sends authorized downlinks (commands and urgent-event acknowledgments) over serial.
- [ ] `tools/fake-tracker/` can drive ingest without hardware.
- [ ] Tests cover decryption, validation, replay rejection, and downlink encoding using the shared test vectors.

## Phase 6: Team state and alert engine

- [ ] Fresh traffic refreshes last-seen, and accepted status updates battery and motion mode.
- [ ] Valid fixes update position and append trail points, without older fixes replacing newer ones.
- [ ] No-fix updates preserve the last valid map position.
- [ ] Each SOS and man-down event is recorded once and triggers an acknowledgment request.
- [ ] Communications loss is raised after three missed intervals at the last reported cadence, allowing for jitter, and cleared by fresh traffic.
- [ ] Geofences are evaluated on valid position updates, and entry or exit is recorded when membership changes.
- [ ] The first valid position and geofence edits establish membership without raising spurious alerts.
- [ ] State is persisted and restored correctly after a service restart.
- [ ] pytest covers every rule and state transition above.

## Phase 7: Command outbox

- [ ] Each submitted message creates a delivery record per intended recipient.
- [ ] Send attempts are recorded and unacknowledged deliveries retry with backoff.
- [ ] Only a matching acknowledgment from the addressed tracker marks its delivery as acknowledged.
- [ ] Exhausted retries record an unconfirmed delivery, and acknowledged recipients receive no further attempts.
- [ ] Outbox resumes pending deliveries after a restart.
- [ ] Tests cover retry, matching, exhaustion, and restart behavior.

## Phase 8: Bus, storage, and API

- [ ] Mosquitto is configured in `deploy/mosquitto/` according to the Phase 1 decisions.
- [ ] Storage layer implements the agreed schema with a migration approach.
- [ ] FastAPI serves a team snapshot.
- [ ] FastAPI accepts geofence changes and message submissions and hands commands to the outbox.
- [ ] WebSockets push state changes only after the corresponding commit.
- [ ] Trail retention policy is enforced.
- [ ] API tests cover snapshots, operator actions, and live update ordering.

## Phase 9: Dashboard

- [ ] Dashboard loads the snapshot, applies live updates, and resynchronizes after reconnecting.
- [ ] Map shows team markers and trails on an offline basemap.
- [ ] Tracker status cards show position, fix, battery, motion mode, and last-seen.
- [ ] Alert feed shows SOS, man-down, communications-loss, and geofence alerts.
- [ ] Operator can draw, edit, and delete geofences.
- [ ] Operator can compose a message, select recipients, and see per-recipient delivery status.
- [ ] Unsaved edits and message drafts stay local until submitted, then the UI shows server-confirmed state.
- [ ] Dashboard is usable on the leader's expected device and screen size.

## Phase 10: End-to-end integration and deployment

- [ ] Pi services run under systemd from `deploy/systemd/` and start in the right order after boot.
- [ ] Device key provisioning works from `deploy/provisioning/` without committing secrets.
- [ ] Local network and operator access work in the field without internet.
- [ ] `tools/gnss-replay/` feeds recorded tracks through the full pipeline for indoor testing.
- [ ] Bench test with three trackers shows positions, trails, SOS, man-down, and messages end to end.
- [ ] Bench test confirms relay delivery when one tracker cannot reach the gateway directly.
- [ ] Bench test confirms recovery after restarting the gateway, each Pi service, and a tracker.

## Phase 11: Man-down tuning

- [ ] Collect labeled motion data for falls and normal activities (sit, kneel, run, jump).
- [ ] Analyze the data in `analysis/notebooks/` and choose detector thresholds.
- [ ] Update firmware thresholds and confirm the detector on the bench.

## Phase 12: Field evaluation

- [ ] Choose a fixed outdoor route with surveyed reference points.
- [ ] Position accuracy: median error ≤ 5 m against a phone GPS reference at 10 marked points.
- [ ] Packet delivery: ≥ 90% at 300 m line of sight on a walk-out test.
- [ ] Alert latency: median SOS-to-dashboard time < 3 s direct and < 6 s relayed.
- [ ] Man-down: ≥ 90% of 20 simulated falls detected and ≤ 1 false alert across 40 normal activities.
- [ ] Relay effectiveness: ≥ 90% of packets delivered from a tracker beyond direct range.
- [ ] Battery life: ≥ 12 hours on a 10,000 mAh power bank at normal update rates.
- [ ] Meshtastic baseline: delivery and latency measured on the same boards and route.
- [ ] Analysis compares tracker logs with command-post records and reports results against each target.

## Phase 13: Wrap-up

- [ ] Final results and analysis are written up in `docs/`.
- [ ] README and `CLAUDE.md` reflect the final system.
- [ ] Setup instructions let a new teammate build, flash, deploy, and run the full system.
- [ ] Demo is prepared and rehearsed.
