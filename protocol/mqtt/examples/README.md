# MQTT payload examples

Each payload schema in [`protocol/mqtt/`](..) has examples here, in a folder named after the schema file.
`valid/<schema>/` holds payloads that must validate, and `invalid/<schema>/` holds payloads that must fail.
`commandpost/tests/protocol/test_mqtt_contract.py` checks both directions for every file.

Every file is one complete payload with no comments.
The file name of an invalid example says why it is invalid, for example `text-non-ascii.json` or `dev-id-zero.json`.
The two JSON examples in `docs/phase1-pi-browser-plan.md` are included verbatim as `valid/fl.up.urgent.v1/plan-example-sos.json` and `valid/fl.down.command.v1/plan-example.json`.

## Invalid examples

| Schema | Example | Reason |
| --- | --- | --- |
| `fl.up.status.v1` | `lat-out-of-range` | `lat_e7` above 900,000,000 |
| `fl.up.status.v1` | `dev-id-zero`, `dev-id-broadcast` | `dev_id` outside 1 to 253 |
| `fl.up.status.v1` | `extra-field` | Unknown top-level member |
| `fl.up.status.v1` | `link-trusted-true` | Hop fields are never trusted |
| `fl.up.status.v1` | `flags-over-255` | The flags byte is one byte |
| `fl.up.status.v1` | `msg-key-malformed` | `msg_key` is not `{dev}:{key_ver}:{counter}` |
| `fl.up.status.v1` | `type-sos` | A status topic carries only `STATUS` |
| `fl.up.status.v1` | `latitude-as-float` | Coordinates keep the integer wire encoding |
| `fl.up.status.v1` | `counter-zero` | Counters start at 1 |
| `fl.up.urgent.v1` | `type-status` | An urgent topic carries only `SOS` and `MAN_DOWN` |
| `fl.up.urgent.v1` | `event-id-zero`, `attempt-zero` | Event IDs and attempts start at 1 |
| `fl.up.urgent.v1` | `missing-body`, `status-body-fields` | The body is required and has the urgent layout |
| `fl.up.urgent.v1` | `wrong-schema-id` | The `schema` member names another schema |
| `fl.up.command-ack.v1` | `result-two` | `result` is 0 or 1 |
| `fl.up.command-ack.v1` | `cmd-id-zero` | Command IDs start at 1 |
| `fl.up.command-ack.v1` | `missing-link` | The link object is required |
| `fl.down.event-ack.v1` | `event-type-status`, `event-type-raw-byte` | `event_type` is `SOS` or `MAN_DOWN` |
| `fl.down.event-ack.v1` | `dev-id-254` | `dev_id` outside 1 to 253 |
| `fl.down.event-ack.v1` | `event-id-over-u16` | `event_id` is 16-bit |
| `fl.down.command.v1` | `text-non-ascii`, `text-typographic-quote`, `text-control-char` | Text must be printable ASCII |
| `fl.down.command.v1` | `text-empty`, `text-too-long` | Text is 1 to 48 characters |
| `fl.down.command.v1` | `attempt-9` | At most 8 attempts |
| `fl.down.command.v1` | `missing-cmd-id` | `cmd_id` is required |
| `fl.down.result.v1` | `outcome-unknown`, `tx-status-five` | Outside the defined values |
| `fl.down.result.v1` | `sent-with-error-status`, `sent-without-counter` | A sent attempt has status 0 and a counter |
| `fl.down.result.v1` | `refused-with-counter` | A refused request used no counter |
| `fl.down.result.v1` | `airtime-negative` | Airtime is unsigned |
| `fl.rpc.outbox.submit.v1` | `text-non-ascii` | Text must be printable ASCII |
| `fl.rpc.outbox.submit.v1` | `recipients-empty`, `recipients-duplicate`, `recipient-command-post` | Recipients are distinct tracker IDs |
| `fl.rpc.outbox.submit.v1` | `recipients-everyone-word` | The only keyword is `all` |
| `fl.rpc.outbox.submit.v1` | `client-ref-too-short` | `client_ref` is 16 to 64 URL-safe characters |
| `fl.rpc.reply.api.v1` | `created-without-seq`, `created-no-deliveries` | A created reply carries `seq` and its deliveries |
| `fl.rpc.reply.api.v1` | `delivery-attempts-9`, `delivery-status-unknown` | Delivery fields outside their ranges |
| `fl.rpc.reply.api.v1` | `rejected-unknown-reason` | Unknown rejection reason |
| `fl.notify.geofences.v1` | `version-zero`, `op-unknown` | Outside the defined values |
| `fl.notify.geofences.v1` | `carries-polygon` | Hints carry no geofence data |
| `fl.notify.commit.v1` | `from-api` | The api only reads commit hints |
| `fl.notify.commit.v1` | `seq-zero`, `seq-string` | `seq` is a positive integer |
| `fl.svc.online.v1` | `unknown-service`, `online-as-string` | Outside the defined values |
| `fl.svc.online.v1` | `bare-false` | Presence is a JSON object, not a bare `false` |
