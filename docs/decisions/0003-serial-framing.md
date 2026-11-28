# 0003: Serial framing between gateway and Pi

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Radio and firmware plan, section 5 (D2)](../phase1-radio-firmware-plan.md#5-d2-serial-framing-between-gateway-and-pi)
- **Answers:** "serial framing"

## Context

The gateway (Heltec WiFi LoRa 32 V4) connects to the Pi over USB serial at 115200 baud.
The link must carry raw LoRa packets both ways plus gateway health, resynchronize after corruption, and never let stray log text break the stream.
Keys live only on the trackers and the Pi, so the gateway should not need to understand packets.

## Decision

- The gateway is a transparent radio modem: it never decrypts, interprets, or changes packets, and holds no keys ([spec 6.3](../../protocol/spec.md#63-gateway-behavior)).
- Frame format ([spec 6.1](../../protocol/spec.md#61-frame-format)): `COBS( frame_type:u8 | seq:u8 | payload:0..255 | crc16:u16 LE ) 0x00`.
- CRC-16/CCITT-FALSE (polynomial `0x1021`, initial `0xFFFF`) covers `frame_type`, `seq`, and `payload`.
- `seq` is a per-direction counter for logging dropped frames.
- The largest encoded frame is 262 bytes including the delimiter; both sides use a 512-byte receive buffer.
- Frame types ([spec 6.2](../../protocol/spec.md#62-frame-types-and-payloads)):

| Type | Name | Direction | Payload |
| --- | --- | --- | --- |
| `0x01` | `RADIO_RX` | Gateway to Pi | `rssi_dbm_x10` i16, `snr_db_x4` i8, `freq_err_hz` i32, `gw_uptime_ms` u32, raw packet |
| `0x02` | `RADIO_TX` | Pi to gateway | `tx_ref` u16, raw packet |
| `0x03` | `TX_RESULT` | Gateway to Pi | `tx_ref` u16, `status` u8, `airtime_ms` u16 |
| `0x04` | `HELLO` | Gateway to Pi | `boot_id` u32, `fw_major` u8, `fw_minor` u8, `fw_patch` u8, `radio_profile_id` u8 |
| `0x05` | `HEARTBEAT` | Gateway to Pi | Five u32 counters and `queue_depth` u8, every 5,000 ms |
| `0x06` | `LOG` | Gateway to Pi | UTF-8 text |
| `0x07` | `HELLO_REQ` | Pi to gateway | Empty |

- All gateway diagnostics are wrapped in `LOG` frames through an `esp_log_set_vprintf` hook; ingest ignores bytes until the first valid frame after a `HELLO`.
- A new `boot_id` tells ingest that the gateway restarted, so pending downlinks are resent.
- The gateway queues at most 8 `RADIO_TX` frames, answers each with a `TX_RESULT`, runs channel activity detection with up to 3 retries after a random 50 to 150 ms wait, and drops packets that fail the PHY CRC (counted in `HEARTBEAT`).
- The Pi stamps receive time on arrival; `gw_uptime_ms` is only for gateway-side latency analysis.

## Alternatives considered

| Aspect | COBS binary (chosen) | Text lines with hex payloads |
| --- | --- | --- |
| Debugging with `idf.py monitor` | Needs a small decoder script | Readable directly |
| Bytes per frame | About 1.02x payload | About 2.2x payload |
| Resynchronization | At every `0x00` | At every newline |
| Stray debug output | Corrupts one frame, caught by the CRC | Ignored as an unparseable line |
| Test vectors | Bytes compare exactly | Formatting must be pinned down |

## Consequences

- A lost or captured gateway exposes no key material.
- Framing is exact and shared with the vectors, at the cost of needing a decoder script in `tools/` to watch the link during bring-up.
- Ingest must never raise on bad input; every bad frame is counted and the next frame survives.

## Departures

The plan left several encodings open; this record fixes them:

- `HELLO` is `boot_id` u32, `fw_major` u8, `fw_minor` u8, `fw_patch` u8, `radio_profile_id` u8 (8 bytes), with FL1 as profile ID 1.
- `HEARTBEAT` is `rx_ok`, `rx_crc_errors`, `tx_ok`, `tx_failed`, `serial_errors` as u32 each, then `queue_depth` u8 (21 bytes).
- `TX_RESULT` status codes are `OK` 0, `CHANNEL_BUSY` 1, `QUEUE_FULL` 2, `TOO_LONG` 3, `RADIO_ERROR` 4.
- COBS is used in its canonical form: a final run of 254 non-zero bytes gets no trailing `0x01` code byte.
- The decoder discards anything longer than 261 bytes before a delimiter, counts it as an overflow, and resynchronizes at the next `0x00`.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_framing.py::test_crc_is_ccitt_false`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_cobs_matches_published_examples`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_encode_vector`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_round_trip_every_length_with_delimiter_bytes`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_payload_longer_than_maximum_is_refused`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_stream_vector`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_stream_vectors_cover_plan_cases`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_recovers_from_random_garbage_without_losing_the_next_frame`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_payload_codecs_round_trip`
- Phase 1: `commandpost/tests/protocol/test_framing.py::test_payload_codecs_reject_bad_lengths`
- Phase 1: vectors in `protocol/test-vectors/frames.json` (`encode`, `stream`).
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 2 bench: confirm whether the V4 serial port is native USB CDC or a bridge chip (the framing does not depend on it).
- Phase 4 bench: the gateway firmware passes `frames.json` and survives boot output and a disconnected Pi.
