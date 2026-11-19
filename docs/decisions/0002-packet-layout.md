# 0002: Packet layout

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Radio and firmware plan, section 4 (D1)](../phase1-radio-firmware-plan.md#4-d1-packet-layout)
- **Answers:** "packet layout"

## Context

Every message type (status, SOS, man-down, acknowledgments, commands, and relay metadata) needs a byte layout that fits LoRa airtime, carries the fields the security track needs, and decodes without a reference packet.
The proposal requires AES-GCM, a stable logical ID across retries, and relays that preserve origin and destination.

## Decision

- A fixed 10-byte header, an encrypted fixed-layout body, and a full 16-byte GCM tag ([spec section 3](../../protocol/spec.md#3-packet-layout)).
- All multi-byte integers are little-endian.
- Header ([spec 3.1](../../protocol/spec.md#31-header)): `ver_type` (version 1 in the high 3 bits, type in the low 5), `net_id`, `src`, `dst`, `counter` u32, then `hop` (`hop_count` bits 0 to 1, `hop_limit` bits 2 to 3, bits 4 to 7 zero) and `last_hop`.
  The first 8 bytes are the AAD; `hop` and `last_hop` are not authenticated ([0010](0010-relay-metadata.md)).
- Message types and sizes on air ([spec 3.2](../../protocol/spec.md#32-message-types)):

| Type | Name | Direction | Body | Total |
| --- | --- | --- | --- | --- |
| `0x01` | `STATUS` | Tracker to CP | 19 | 45 |
| `0x02` | `SOS` | Tracker to CP | 16 | 42 |
| `0x03` | `MAN_DOWN` | Tracker to CP | 16 | 42 |
| `0x04` | `EVENT_ACK` | CP to tracker | 3 | 29 |
| `0x05` | `COMMAND` | CP to tracker | 4 + text (0 to 48) | 30 to 78 |
| `0x06` | `COMMAND_ACK` | Tracker to CP | 3 | 29 |

- Bodies ([spec 3.3](../../protocol/spec.md#33-bodies)): `STATUS` carries `fix_time` u32, `lat_e7` i32, `lon_e7` i32, `speed_cms` u16, `hdop_x10` u8, `sats` u8, `battery_mv` u16, `flags` u8.
  `SOS` and `MAN_DOWN` carry `event_id` u16, `attempt` u8, the last valid `fix_time`, `lat_e7`, `lon_e7`, and `flags`.
  `EVENT_ACK` echoes `event_id` and `event_type`; `COMMAND` carries `cmd_id`, `attempt`, `text_len`, and printable ASCII text; `COMMAND_ACK` carries `cmd_id` and `result` (0 accepted, 1 duplicate).
- Relay metadata is not a message type: it is the `hop` and `last_hop` header bytes, so a relayed copy differs from the original only in those two bytes.
- Link diagnostics (RSSI, SNR) are added by the gateway in the serial frame, not on air.
- Receivers reject bad packets with a named reason ([spec 3.4](../../protocol/spec.md#34-receive-order-and-reject-reasons)): `truncated`, `trailing_bytes`, `unsupported_version`, `unknown_type`, `reserved_bits`, `hop_fields`, `wrong_network`, `sender_or_direction`, `auth_failed`, `body_invalid`.
- A tracker shows `?` in place of any received text byte outside `0x20` to `0x7E`, and `dst = 0xFF` is never used for encrypted traffic.

## Alternatives considered

| Aspect | Full layout (chosen) | Compact layout (8-byte tag, 2-byte counter, delta positions) |
| --- | --- | --- |
| `STATUS` airtime at FL1 | 77 ms | About 56 ms |
| Forgery resistance | 128-bit tag | 64-bit tag, safe only with limits on forgery attempts |
| Counter lifetime | 2^32 transmissions, never wraps in practice | 65,536 transmissions, wrap handling needed |
| Position encoding | Absolute, any packet decodes alone | Depends on a reference packet |
| Complexity | Low | Higher in firmware and ingest |

## Consequences

- The largest packet is 78 bytes, well inside the LoRa payload limit, and every type stays under the dwell limit ([0004](0004-lora-settings.md)).
- Any single packet places a marker; an alert carries its own last known position.
- Absolute coordinates and 32-bit counters cost a few bytes that the channel budget easily absorbs.

## Departures

- The radio plan sized the `STATUS` body at 18 bytes, but its own fields (4 + 4 + 4 + 2 + 1 + 1 + 2 + 1) total 19.
  The field table was kept and the sizes corrected: `STATUS` is 45 bytes on air and takes 77 ms at FL1, not 44 bytes and 72 ms.
  The plans are being corrected to match.
- `FIX_VALID` rules are made exact: in `STATUS` it is set exactly when `fix_time != 0`; in `SOS` and `MAN_DOWN`, which carry the last valid fix after the fix may be lost, `FIX_VALID` reports the current GNSS state and only implies `fix_time != 0`.
- `event_id`, `cmd_id`, and `attempt` start at 1; a value of 0 is rejected as `body_invalid`.
- A `COMMAND` with `text_len` 0 is valid on the wire (the plan's 30-byte minimum), but the API only accepts 1 to 48 characters ([0016](0016-http-and-live-sync.md)).
- The plan listed four negative cases; the reject reasons are extended to the ten named above so ingest can count every rejection by cause.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_packet.py::test_encode_matches_vector`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_decode_round_trips`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_every_type_has_min_max_and_typical_vectors`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_packet_fits_lora_payload_limit`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_sizes_per_type`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_negative_vector_rejected_with_named_reason`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_negative_vectors_cover_plan_cases`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_command_text_must_be_printable_ascii`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_tracker_shows_question_mark_for_bytes_outside_range`
- Phase 1: `commandpost/tests/protocol/test_packet.py::test_broadcast_is_never_encrypted_traffic`
- Phase 1: vectors in `protocol/test-vectors/packets.json` (`positive`, `negative`).
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 3 bench: the C codec in `firmware/common/` passes `packets.json` in the host-built Unity tests.
- Phase 5 bench: ingest counts rejections by these reasons on frames replayed with `tools/fake-tracker`.
