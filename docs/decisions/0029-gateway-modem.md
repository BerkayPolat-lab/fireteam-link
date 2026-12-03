# 0029: Gateway as a framed modem on native USB

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B9](../phase2-hardware-bringup-plan.md#b9-gateway-as-a-framed-modem-on-native-usb)
- **Answers:** "How the gateway carries frames between the radio and the Pi, where its diagnostics go, and what happens when USB is unplugged"

## Context

[Decision 0003](0003-serial-framing.md) and [spec section 6](../../protocol/spec.md#6-serial-framing) define the frames: COBS with a CRC-16, and the types `RADIO_RX`, `RADIO_TX`, `TX_RESULT`, `HELLO`, `HEARTBEAT`, `LOG`, and `HELLO_REQ`.
The WiFi LoRa 32 V4 has no USB-to-UART bridge; its USB port is the ESP32-S3's own USB Serial/JTAG controller.
Any text on that port would corrupt the binary stream.

## Decision

- The link to the Pi is the USB Serial/JTAG port, through ESP-IDF's `usb_serial_jtag` driver.
- The ESP-IDF console is on UART0 (`CONFIG_ESP_CONSOLE_UART_DEFAULT`, no secondary console), and an `esp_log_set_vprintf` hook sends every log line as a `LOG` frame.
  Bench records travel the same way, as `LOG` frames starting with `@{`.
- The framer and decoder are the shared C code in [`firmware/common/src/framing.c`](../../firmware/common/src/framing.c), checked against every Phase 1 framing vector.
- Tasks:
  - USB reader: decodes frames; `RADIO_TX` goes into a queue of 8 (`TX_RESULT` 2 when full, 3 when the packet is longer than 78 bytes); `HELLO_REQ` is answered with `HELLO`.
  - Radio: transmits queued packets and answers each with `TX_RESULT`; sends every received packet as `RADIO_RX` and drops packets that fail the CRC, counting them.
  - Writer: the only task that writes to USB, numbering frames with `seq`.
  - Heartbeat: `HEARTBEAT` every 5 s, and a health record every 10 s.
- `boot_id` is a random 32-bit value per boot; `HELLO` reports firmware 0.2.0 and radio profile 1.
- When USB is unplugged the gateway keeps receiving, drops the frames it cannot send, and counts them in `HEARTBEAT` `serial_errors`.
  When USB returns it sends `HELLO` with the same `boot_id` and resumes without a reset.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Console and frames on the same port | Any boot or log text corrupts frames, and the Pi would have to tell them apart |
| UART0 to the Pi through an adapter | Adds a part, when the board already has native USB |
| Queue frames while unplugged | Stale positions would arrive in a burst after a replug; the Pi already handles loss |

## Consequences

- A radio configuration dump exceeds the 255-byte LOG payload limit.
  The gateway emits two complete `radio_part` JSON records with a shared `id` and `part` values 1 and 2.
  Part 1 carries the configured modulation parameters and part 2 carries hardware and airtime diagnostics.
  The bench host combines a matching pair into its existing `radio` dictionary and discards unmatched parts across reconnects or HELLO frames.
  Existing complete `radio` records from older firmware remain accepted by the host.
  An oversized gateway record increments the serial error counter instead of emitting truncated JSON.
- The gateway can miss a `HELLO_REQ` sent the moment the port opens, so ingest repeats it at least 2 s apart until a `HELLO` arrives.
  The 2 s wait is a local ingest choice, not a spec value, and uses a monotonic clock.
  Serial writes time out after 1 s, and a failed write closes and reopens the port.
  The reopened link starts with a lone `0x00`, which receivers skip, and a new `HELLO_REQ`, so a partly sent frame cannot leave the two sides out of step.
- The Pi's ingest reads only frames, and every gateway diagnostic arrives in the same stream.
- A pulled cable at the command post never restarts the gateway.
- The ESP32-S3's ROM still prints a few lines of boot text on USB at every reset; the Pi's decoder counts them as bad frames and synchronizes on the first frame delimiter.

## Departures

- The plan said frames dropped while unplugged are counted in `HEARTBEAT`.
  They are counted in `serial_errors` together with bad frames from the Pi, because the Phase 1 `HEARTBEAT` layout has one serial error counter.

## Verified by

- Phase 2: `firmware/common/test/p2_framing.c`: `test_encode_vectors` and `test_stream_vectors` run every Phase 1 framing vector, plus `test_crc_check_value`, `test_cobs_canonical_run_of_254`, `test_cobs_rejects_zero_and_overrun`, and `test_payload_too_long_is_refused`.
- Phase 2: `commandpost/tests/bench/test_link.py::test_gateway_link_keeps_every_frame_kind`
- Phase 5: every test in `commandpost/tests/ingest/test_hello_retry.py`, and `test_a_lost_first_hello_req_is_repeated` and `test_a_stuck_gateway_is_reopened_and_recovers` in `commandpost/tests/ingest/test_service_serial.py`
- CI: the Firmware host tests job; the Firmware job builds the gateway.
- Phase 2 bench: `tools/bench/gateway_loopback.py`: 1,000 frames echoed over the air, and a USB unplug and replug.
