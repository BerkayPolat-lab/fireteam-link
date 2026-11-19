# 0014: MQTT topics, payloads, and delivery settings

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Pi and browser plan, section 4 (P1)](../phase1-pi-browser-plan.md#4-p1-mqtt-topics-payloads-and-delivery-settings)
- **Answers:** "MQTT topics", "payloads and delivery settings"

## Context

Mosquitto is the proposal's internal bus between Pi services ([0013](0013-service-architecture.md)).
Messages must survive a service restart, consumers must be safe against duplicates, ingest may send only authorized downlinks, and nothing on the bus may become a second source of truth next to SQLite.

## Decision

- **Broker**: Mosquitto 2 on `127.0.0.1:1883` only, no anonymous access, one user per service (`fl-ingest`, `fl-state`, `fl-outbox`, `fl-api`), and an ACL granting each user exactly the topics it publishes and subscribes to ([`deploy/mosquitto/`](../../deploy/mosquitto/README.md)).
- **Topics** ([spec section 10](../../protocol/spec.md#10-mqtt-bus)), all under `fl/v1/`, listed machine-readably in [`protocol/mqtt/topics.json`](../../protocol/mqtt/topics.json):

| Topic | Publisher | Subscriber | QoS | Retained | Expiry |
| --- | --- | --- | --- | --- | --- |
| `up/status/{dev}` | ingest | state | 1 | No | None |
| `up/urgent/{dev}` | ingest | state | 1 | No | None |
| `up/command-ack/{dev}` | ingest | outbox | 1 | No | None |
| `down/event-ack/{dev}` | state | ingest | 1 | No | 10 s |
| `down/command/{dev}` | outbox | ingest | 1 | No | 10 s |
| `down/result/{dev}` | ingest | outbox | 1 | No | None |
| `rpc/outbox/submit` | api | outbox | 1 | No | 5 s |
| `rpc/reply/api` | outbox | api | 1 | No | 5 s |
| `notify/geofences` | api | state | 1 | No | None |
| `notify/commit` | ingest, state, outbox | api | 0 | No | None |
| `svc/{service}/online` | each service | api | 1 | Yes | None |

- **Delivery**: MQTT v5 everywhere; fixed client IDs, `clean_start = False`, and a one-hour session expiry, so QoS 1 messages queue while a service restarts.
- Every consumer is idempotent: transmissions carry `msg_key = "{dev}:{key_ver}:{counter}"`, urgent events dedupe by logical ID, positions by `fix_time`, and acknowledgments by `cmd_id`.
- Only service presence is retained; SQLite is the only source of truth.
- Lost messages after a broker crash are recovered by the next status, the tracker's or outbox's retries, or the API's 500 ms poll.
- **Authorized downlinks**: only `fl-state` may publish `down/event-ack` and only `fl-outbox` may publish `down/command`, and ingest checks that the request matches a committed `urgent_events` or `deliveries` row before encoding.
- **Payloads**: compact UTF-8 JSON with a `schema` field such as `fl.up.urgent/1`, validated by `protocol/mqtt/<name>.v1.schema.json`, with valid and invalid examples in `protocol/mqtt/examples/`.
  Values keep the wire encoding (`lat_e7`, `battery_mv`, the raw `flags` byte), and hop fields are marked `"trusted": false`.
- The API submits operator messages with an MQTT v5 request (response topic and correlation data) and waits up to 3 s, answering 503 on timeout.

## Alternatives considered

| Aspect | QoS 1, persistent sessions, no retained state (chosen) | QoS 0 with retained latest values |
| --- | --- | --- |
| Message lost while a subscriber restarts | Queued | Lost; only the latest value survives |
| Duplicates | Possible; handlers are idempotent | None |
| Sources of truth | SQLite only | SQLite and retained topics can disagree |

| Aspect | JSON with schemas (chosen) | CBOR or Protocol Buffers |
| --- | --- | --- |
| Readability on the bench | `mosquitto_sub` shows it | Needs a decoder |
| Size and CPU | Larger, irrelevant at a few messages per second | Smaller |
| Contract checking | JSON Schema in CI | Generated code |

## Consequences

- A service restart loses nothing while the broker stays up, and a broker crash loses nothing that a retry or SQLite cannot recover.
- Payloads are readable during bench tests with `mosquitto_sub`.
- Each new topic needs an entry in `topics.json`, a schema, examples, and an ACL line, and the tests fail until all four agree.

## Departures

- The plan's illustrative ACL granted `fl-ingest` `write fl/v1/up/#`; the committed ACL lists each topic with `+` for the device or service and uses no `#` wildcard, so the ACL equals the topic table exactly.
- `down/result` carries an `outcome` (`sent`, `failed`, or `refused`), the downlink `counter` when sent, and the raw `tx_status`, which the plan left unspecified.
- `down/event-ack` carries a `request_id` and the `msg_key` of the copy being acknowledged.
- Presence is an object with `service` and `online`, whose retained last will has `online: false`, rather than a bare `false`.
- `notify/commit` carries the publishing `service` and the newest `seq`, and `notify/geofences` carries only the ID, version, and operation, never the polygon.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_schema_is_valid_2020_12`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_schema_is_strict_and_names_itself`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_valid_example_validates`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_invalid_example_fails`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_every_schema_has_examples`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_every_topic_has_schema_and_valid_example`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_plan_examples_are_included_and_validate`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_uplink_examples_have_consistent_msg_key`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_topics_match_plan_table`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_topics_match_constants`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_acl_grants_exactly_the_topic_table`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_acl_downlink_publishers_are_exclusive`
- Phase 1: `commandpost/tests/protocol/test_mqtt_contract.py::test_broker_conf_has_p1_settings`
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 8 bench: a broker started from the committed configuration refuses each user every topic outside its ACL.
