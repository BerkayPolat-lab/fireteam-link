# Decision records

Each record captures one decision (0001 to 0020 from Phase 1, 0021 to 0031 from Phase 2, 0032 to 0042 from Phase 3, 0043 from Phase 7, 0044 from Phase 8, and 0045 from Phases 9 and 10): the context, the decision, the alternatives considered, the consequences, any departure from the proposal or the plans, and the checks that verify it.
The plans in [`docs/`](../) hold the full reasoning, and [`protocol/spec.md`](../../protocol/spec.md) holds the resulting wire and interface rules.
A record that changes later is superseded by a new record rather than rewritten.

## Index

| Number | Title | Status | Plan section | Proposal open decision it answers |
| --- | --- | --- | --- | --- |
| [0001](0001-protocol-definition.md) | Protocol definition and sharing | Accepted | [Radio plan D0](../phase1-radio-firmware-plan.md#3-firmware-structure-and-d0-how-the-protocol-is-shared) | Packet layout (how it is shared) |
| [0002](0002-packet-layout.md) | Packet layout | Accepted | [Radio plan D1](../phase1-radio-firmware-plan.md#4-d1-packet-layout) | Packet layout |
| [0003](0003-serial-framing.md) | Serial framing between gateway and Pi | Accepted | [Radio plan D2](../phase1-radio-firmware-plan.md#5-d2-serial-framing-between-gateway-and-pi) | Serial framing |
| [0004](0004-lora-settings.md) | LoRa settings (radio profile FL1) | Accepted | [Radio plan D3](../phase1-radio-firmware-plan.md#6-d3-lora-settings) | LoRa settings |
| [0005](0005-retry-timing.md) | Retry, backoff, and jitter | Accepted | [Radio plan D4](../phase1-radio-firmware-plan.md#7-d4-retry-backoff-and-jitter) | Retry and jitter values |
| [0006](0006-tracker-interaction.md) | Tracker interaction | Accepted | [Radio plan D5](../phase1-radio-firmware-plan.md#8-d5-cancel-input-message-presentation-and-man-down-rearming) | Motion thresholds, cancel input, tracker message presentation, man-down rearming behavior |
| [0007](0007-key-provisioning.md) | Device identity and key provisioning | Accepted | [Security plan S1](../phase1-security-ordering-plan.md#4-s1-device-identity-and-key-provisioning) | Per-device key provisioning |
| [0008](0008-nonces-and-counters.md) | Nonces and counters across restarts | Accepted | [Security plan S2](../phase1-security-ordering-plan.md#5-s2-nonces-and-counters-across-restarts) | Nonce and counter handling across restarts |
| [0009](0009-replay-window.md) | Replay window and duplicate detection | Accepted | [Security plan S3](../phase1-security-ordering-plan.md#6-s3-replay-window-and-duplicate-detection) | Replay window |
| [0010](0010-relay-metadata.md) | Relay metadata protection | Accepted | [Security plan S4](../phase1-security-ordering-plan.md#7-s4-relay-metadata-protection) | Relay metadata protection |
| [0011](0011-logical-message-ids.md) | Logical message IDs | Accepted | [Security plan S5](../phase1-security-ordering-plan.md#8-s5-logical-message-ids) | None directly; the `plan.md` logical ID milestone |
| [0012](0012-sample-ordering.md) | Ordering of delayed position samples | Accepted | [Security plan S6](../phase1-security-ordering-plan.md#9-s6-ordering-of-delayed-position-samples) | How to order delayed position samples |
| [0013](0013-service-architecture.md) | Command-post service architecture | Accepted | [Pi plan P0](../phase1-pi-browser-plan.md#3-p0-command-post-service-architecture) | Supports the Pi and browser items |
| [0014](0014-mqtt-bus.md) | MQTT topics, payloads, and delivery settings | Accepted | [Pi plan P1](../phase1-pi-browser-plan.md#4-p1-mqtt-topics-payloads-and-delivery-settings) | MQTT topics, payloads and delivery settings |
| [0015](0015-sqlite-schema.md) | SQLite schema | Accepted | [Pi plan P2](../phase1-pi-browser-plan.md#5-p2-sqlite-schema) | SQLite schema |
| [0016](0016-http-and-live-sync.md) | HTTP routes and snapshot plus WebSocket synchronization | Accepted | [Pi plan P3](../phase1-pi-browser-plan.md#6-p3-http-routes-and-snapshot-plus-websocket-synchronization) | HTTP routes, snapshot and WebSocket synchronization |
| [0017](0017-network-and-time.md) | Local networking and time | Accepted | [Pi plan P4](../phase1-pi-browser-plan.md#7-p4-local-networking-and-time) | Local networking |
| [0018](0018-operator-access.md) | Operator access control | Accepted | [Pi plan P5](../phase1-pi-browser-plan.md#8-p5-operator-access-control) | Operator access |
| [0019](0019-offline-basemap.md) | Offline basemap | Accepted | [Pi plan P6](../phase1-pi-browser-plan.md#9-p6-offline-basemap) | Offline basemap assets |
| [0020](0020-trail-retention.md) | Trail retention | Accepted | [Pi plan P7](../phase1-pi-browser-plan.md#10-p7-trail-retention) | Trail retention |
| [0021](0021-pin-assignments.md) | Pin assignments for the Tracker V2 and the WiFi LoRa 32 V4 | Accepted | [Phase 2 plan B1](../phase2-hardware-bringup-plan.md#b1-pins-from-the-schematic-of-the-exact-board-revision) | None directly; the Phase 2 wiring milestone |
| [0022](0022-firmware-structure-and-host-tests.md) | Firmware structure and host tests | Accepted | [Phase 2 plan B2](../phase2-hardware-bringup-plan.md#b2-bring-up-code-in-the-final-firmware-structure) | None directly; supports every firmware milestone |
| [0023](0023-gnss.md) | GNSS reading and fix validity | Accepted | [Phase 2 plan B3](../phase2-hardware-bringup-plan.md#b3-gnss-over-uart-with-a-portable-nmea-parser) | None directly; the Phase 2 GNSS milestone |
| [0024](0024-imu.md) | MPU-6050 ranges, filter, and bounded reads | Accepted | [Phase 2 plan B4](../phase2-hardware-bringup-plan.md#b4-mpu-6050-ranges-filter-and-bounded-reads) | Motion thresholds (the sensor side) |
| [0025](0025-battery-reading.md) | Battery reading and percentage | Accepted | [Phase 2 plan B5](../phase2-hardware-bringup-plan.md#b5-battery-voltage-from-a-calibrated-gated-divider) | None directly; the Phase 2 battery level milestone |
| [0026](0026-lipo-pack.md) | LiPo pack acceptance and the battery-life test | Accepted | [Phase 2 plan B6](../phase2-hardware-bringup-plan.md#b6-lipo-pack-acceptance-and-runtime-measurement) | None directly; the Phase 2 battery milestones |
| [0027](0027-inputs-and-buzzer.md) | Button debounce and buzzer patterns | Accepted | [Phase 2 plan B7](../phase2-hardware-bringup-plan.md#b7-buttons-on-polled-debounce-logic-and-a-passive-buzzer-on-ledc) | Cancel input (the input layer) |
| [0028](0028-radio.md) | Radio driver, front-end control, and power calibration | Accepted | [Phase 2 plan B8](../phase2-hardware-bringup-plan.md#b8-radio-through-radiolib-with-explicit-front-end-control) | LoRa settings (on the hardware) |
| [0029](0029-gateway-modem.md) | Gateway as a framed modem on native USB | Accepted | [Phase 2 plan B9](../phase2-hardware-bringup-plan.md#b9-gateway-as-a-framed-modem-on-native-usb) | Serial framing (on the hardware) |
| [0030](0030-health.md) | Health records and watchdogs | Accepted | [Phase 2 plan B10](../phase2-hardware-bringup-plan.md#b10-health-telemetry-and-watchdogs) | None directly; the Phase 2 gate |
| [0031](0031-bench-scripts.md) | Bench scripts with recorded, re-checked results | Accepted | [Phase 2 plan B11](../phase2-hardware-bringup-plan.md#b11-bench-scripts-with-recorded-results) | None directly; the Phase 2 bench checks |
| [0032](0032-portable-core.md) | Portable tracker core with injected ports | Accepted | [Phase 3 plan T1](../phase3-tracker-firmware-plan.md#t1-portable-core-with-injected-ports) | None directly; supports every Phase 3 milestone |
| [0033](0033-host-test-toolchain.md) | Host test toolchain, coverage, and traceability | Accepted | [Phase 3 plan T2](../phase3-tracker-firmware-plan.md#t2-host-test-toolchain-and-traceability) | None directly; the Phase 3 CI milestone |
| [0034](0034-generated-constants.md) | Generated C constants with compile-time size checks | Accepted | [Phase 3 plan T3](../phase3-tracker-firmware-plan.md#t3-generated-c-constants) | None directly; the Phase 3 conformance gate |
| [0035](0035-aes-gcm-mbedtls.md) | AES-GCM through Mbed TLS on the host and the board | Accepted | [Phase 3 plan T4](../phase3-tracker-firmware-plan.md#t4-aes-gcm-through-mbed-tls-on-host-and-board) | None directly; the Phase 3 shared code milestone |
| [0036](0036-radio-owner-and-priority-queue.md) | One radio owner with a priority transmit queue | Accepted | [Phase 3 plan T5](../phase3-tracker-firmware-plan.md#t5-one-radio-owner-with-a-priority-transmit-queue) | Retry and jitter values (on the hardware) |
| [0037](0037-fl-state-partition.md) | Security state in its own NVS partition | Accepted | [Phase 3 plan T6](../phase3-tracker-firmware-plan.md#t6-security-state-in-its-own-nvs-partition) | Nonce and counter handling across restarts (on the hardware) |
| [0038](0038-integer-detector.md) | Integer man-down detector driven by sample count | Accepted | [Phase 3 plan T7](../phase3-tracker-firmware-plan.md#t7-integer-man-down-detector-driven-by-sample-count) | Motion thresholds (the detector) |
| [0039](0039-state-tables.md) | State machines keyed to the spec table, and message presentation | Accepted | [Phase 3 plan T8](../phase3-tracker-firmware-plan.md#t8-state-machines-keyed-to-the-spec-table) | Cancel input, tracker message presentation, man-down rearming behavior (in the firmware) |
| [0040](0040-relay-by-provisioning.md) | Relay enabled by provisioning | Accepted | [Phase 3 plan T9](../phase3-tracker-firmware-plan.md#t9-relay-enabled-by-provisioning) | None directly; the Phase 3 relay milestone |
| [0041](0041-littlefs-log.md) | Evaluation log in LittleFS | Accepted | [Phase 3 plan T10](../phase3-tracker-firmware-plan.md#t10-evaluation-log-in-littlefs) | None directly; the Phase 3 local log milestone |
| [0042](0042-bench-build-and-gate.md) | Bench build and gate harness | Accepted | [Phase 3 plan T11](../phase3-tracker-firmware-plan.md#t11-bench-build-and-gate-harness) | None directly; the Phase 3 gate |
| [0043](0043-outbox-recovery.md) | Outbox recovery and final acknowledgment window | Accepted | [Phase 7](../plan.md#phase-7-command-outbox) | Command delivery completion and crash recovery |
| [0044](0044-api-runtime.md) | API runtime and retained change sequence | Accepted | [Phase 8](../plan.md#phase-8-bus-storage-and-api) | API runtime conformance and retention |
| [0045](0045-demo-deployment.md) | Dashboard and classroom demo deployment | Accepted | [Phase 10](../plan.md#phase-10-end-to-end-integration-and-deployment) | Local demo, deployment and alerts after ID wrap |

## Proposal open decisions

Every open decision in [the proposal](../Fireteam_Link_Implementation_Proposal.pdf) and the record or records that answer it.

| Proposal open decision | Records |
| --- | --- |
| packet layout | 0001, 0002 |
| serial framing | 0003 |
| LoRa settings | 0004 |
| retry and jitter values | 0005 |
| motion thresholds | 0006 |
| cancel input | 0006 |
| tracker message presentation | 0006 |
| man-down rearming behavior | 0006 |
| per-device key provisioning | 0007 |
| nonce and counter handling across restarts | 0008 |
| replay window | 0009 |
| relay metadata protection | 0010 |
| how to order delayed position samples | 0012 |
| MQTT topics | 0014, 0013 |
| payloads and delivery settings | 0014 |
| SQLite schema | 0015, 0013 |
| HTTP routes | 0016 |
| snapshot and WebSocket synchronization | 0016, 0013 |
| local networking | 0017 |
| operator access | 0018 |
| offline basemap assets | 0019 |
| trail retention | 0020 |

## Record template

Every record uses exactly these sections, in this order.

```markdown
# NNNN: Title

- **Status:** Accepted
- **Date:** YYYY-MM-DD
- **Plan:** a link to the plan section, such as ../phase1-radio-firmware-plan.md#4-d1-packet-layout
- **Answers:** "the proposal's open decision, quoted"

## Context

What forces the decision: requirements from the proposal, inputs from other records, constraints.

## Decision

What was decided, condensed, with links into protocol/spec.md for the exact rules.

## Alternatives considered

The plan's trade-off tables, condensed to the rows that decided it.

## Consequences

What follows from the decision, good and bad.

## Departures

Any departure from the proposal or the plan, with the reason, or "None.".

## Verified by

- Phase 1: `commandpost/tests/protocol/test_x.py::test_name`
- CI: the job and check that runs it.
- Phase N bench: the later check that confirms it on hardware or in the running system.
```

Tests that verify a record carry `@pytest.mark.decision("NNNN")`, so `grep -rn 'decision("NNNN")' commandpost/tests` lists them.
