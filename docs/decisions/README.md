# Decision records

Each record captures one Phase 1 decision: the context, the decision, the alternatives considered, the consequences, any departure from the proposal or the plans, and the checks that verify it.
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
