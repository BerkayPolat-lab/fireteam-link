# Phase 1 Plan: Radio and Firmware Interface Contracts

This document plans the five "Radio and firmware" milestones of Phase 1 in [`plan.md`](plan.md).
It records the chosen approach for each decision.
Each decision keeps a trade-off table against the option that was considered and not chosen, for reference.
Each decision becomes a record in [`decisions/`](decisions/), and the wire details move into `protocol/`.

The firmware stack is ESP-IDF in C, as set by the proposal.
The example in [`firmware/examples/button_triggered_imu_reading/`](../firmware/examples/button_triggered_imu_reading/), which reads the MPU-6050 on a button interrupt and shows the result on an LCD, illustrates the expected code style: its project structure, its split between interrupt and task context, and its error handling.
It is a reference, not a source of truth.
Its concrete values (pin numbers, FreeRTOS tick rate, sensor full-scale ranges, component versions) belong to a lab board and are not inherited; the Heltec pin layout and the bring-up in Phase 2 decide them.

The code snippets below illustrate shapes and interfaces only.
They are not implementations, and nothing in this document is meant to be copied into the repository as-is.

## Contents

1. [Scope and inputs](#1-scope-and-inputs)
2. [Deliverables](#2-deliverables)
3. [Firmware structure and D0: how the protocol is shared](#3-firmware-structure-and-d0-how-the-protocol-is-shared)
4. [D1: Packet layout](#4-d1-packet-layout)
5. [D2: Serial framing between gateway and Pi](#5-d2-serial-framing-between-gateway-and-pi)
6. [D3: LoRa settings](#6-d3-lora-settings)
7. [D4: Retry, backoff, and jitter](#7-d4-retry-backoff-and-jitter)
8. [D5: Cancel input, message presentation, and man-down rearming](#8-d5-cancel-input-message-presentation-and-man-down-rearming)
9. [Dependencies on the Security and ordering track](#9-dependencies-on-the-security-and-ordering-track)
10. [How the decisions will be validated](#10-how-the-decisions-will-be-validated)
11. [Work breakdown](#11-work-breakdown)
12. [Open questions](#12-open-questions)

## 1. Scope and inputs

### Milestones covered

- Define the packet layout for every message type (status, SOS, man-down, acknowledgment, command, and relay metadata).
- Define the serial framing between the gateway and the Pi.
- Choose LoRa settings (spreading factor, bandwidth, coding rate, power) within 915 MHz regulatory limits.
- Choose retry, backoff, and jitter values for status reports, urgent events, and commands.
- Decide the cancel input, how trackers present received messages, and man-down rearming behavior.

### Fixed inputs from the proposal

These come from [the proposal](Fireteam_Link_Implementation_Proposal.pdf) and are treated as constraints, not choices.

| Constraint | Source |
| --- | --- |
| Three trackers (Heltec Wireless Tracker V2, ESP32-S3 + SX1262 + UC6580 GNSS) and one gateway (Heltec WiFi LoRa 32 V4) | Section 02, 03 |
| Firmware stack: ESP-IDF in C, FreeRTOS, RadioLib, an NMEA parser, `espressif/mpu6050`, LVGL, and mbedTLS | Section 03, 04 |
| Encrypted 915 MHz LoRa, AES-GCM via mbedTLS on firmware and `cryptography` on the Pi | Section 03, 04 |
| Status every 10 s while moving and 60 s while still, with random jitter | Section 03 |
| SOS sends immediately, urgent events retry with backoff until acknowledged | Section 03 |
| Man-down: impact, orientation change, 30 s stillness, then a 15 s buzzer countdown | Section 03 |
| Relay rebroadcasts once with a seen cache and hop limit of two, in both directions, preserving origin and destination | Section 03 |
| Retries keep a stable logical ID and stay eligible for relay as new transmission attempts | Interface design decisions |
| Urgent-event ACK means "the Pi recorded it", command ACK means "the tracker accepted it" | Interface design decisions |
| Alert latency: median under 3 s direct and under 6 s relayed | Section 05 |
| Packet delivery at least 90% at 300 m line of sight | Section 05 |
| Battery life at least 12 h on the team's 3.7 V LiPo pack, an assumption tested first in Phase 2 (see [`plan.md`](plan.md#phase-2-hardware-bring-up)) | Section 05 |

### Expected code style

These patterns come from the reference example and apply to all firmware in this plan.

| Aspect | Pattern |
| --- | --- |
| Project structure | ESP-IDF project with `main/`, a grouped `pin_config.h`, a separate display config header, `main/idf_component.yml`, and `sdkconfig.defaults` |
| Dependencies | ESP Component Manager, with versions pinned where the API matters |
| Interrupts | ISR in IRAM that only sets a `volatile bool`; I2C, SPI, and LVGL work happens in a task |
| Buttons | Internal pull-up, falling-edge interrupt, a task that polls the flag, re-reads the level after a debounce delay, and waits for release so one press is one action |
| Sensor errors | Reported on the log and the display and retried, never fatal |
| Display | LVGL through `esp_lvgl_port` and `esp_lcd`; strings formatted with `snprintf` before `lv_label_set_text`, because LVGL's own formatter has no float support; every LVGL call inside `lvgl_port_lock` |
| Logging | `ESP_LOGx` with a per-file `TAG` |

### Out of scope

Key provisioning, nonce construction, replay windows, relay metadata protection, and ordering of delayed samples belong to the "Security and ordering" milestones.
This plan reserves the fields those decisions need and lists the assumptions it makes in [section 9](#9-dependencies-on-the-security-and-ordering-track).
Detector thresholds are tuned in Phase 11; this plan only proposes starting values.
A formal regulatory check of the radio profile is not part of this phase.

## 2. Deliverables

| Deliverable | Path |
| --- | --- |
| Decision record per decision (D0 to D5) | `docs/decisions/0001-protocol-definition.md` to `docs/decisions/0006-tracker-interaction.md` |
| Protocol specification (packet layout, serial framing, radio profile, timing constants) | `protocol/spec.md` |
| Shared test vectors for packets and serial frames | `protocol/test-vectors/*.json` |

Each decision record should state the context, the decision, the alternatives considered, and the consequences, using the trade-off tables below as a starting point.

## 3. Firmware structure and D0: how the protocol is shared

The stack is fixed by the proposal, so this section first lays out the project structure every snippet in this plan assumes.
D0 then decides how the protocol is written down and kept consistent between the firmware and Python (Pi ingest).

### Project structure

`firmware/tracker/` and `firmware/gateway/` are already ESP-IDF projects with placeholder `main.c` files; this is the layout they grow into.

```
firmware/
  common/                      ESP-IDF component, plain C11, no ESP-IDF headers in src/
    CMakeLists.txt
    include/fl/                wire.h, messages.h, serial_frame.h, timing.h, man_down.h
    src/
    test/                      Unity tests built and run on the host
  tracker/
    CMakeLists.txt
    sdkconfig.defaults
    dependencies.lock          committed, so every build resolves the same components
    main/
      CMakeLists.txt
      idf_component.yml        mpu6050, esp_lvgl_port, lvgl, LCD driver, RadioLib, ../../common
      pin_config.h             every GPIO in one place, grouped by peripheral
      tracker_lcd_config.h     panel geometry and LVGL task settings
      main.c                   app_main: set up peripherals, start tasks
      inputs.c  i2c_bus.c  imu.c  display.c  gnss.c  app.c
      radio.cpp                RadioLib wrapped behind a C interface
  gateway/
    (same layout, without imu.c and display.c)
```

- `idf_component.yml` pins every component with `==` where the API matters, and `dependencies.lock` records the exact resolved versions.
- `build/`, `managed_components/`, and the generated `sdkconfig` are git-ignored; `sdkconfig.defaults` is the reviewed source of configuration.
- `pin_config.h` uses the grouped layout of the reference example, with values taken from the Heltec pin layout.
- Peripherals the device cannot run without use `ESP_ERROR_CHECK`, while sensors report errors, show them on the display, and retry, so one missing part does not stop the tracker from sending SOS.
  Unity assertions are only used in tests.
- RadioLib is the one C++ library in the stack, so it lives in `radio.cpp` behind a small `extern "C"` interface, and everything else stays in C.
  Its ESP-IDF HAL refuses to build below a 1000 Hz FreeRTOS tick unless `RADIOLIB_RELAX_RTOS_TICK` is defined, so the tick rate is chosen during radio bring-up rather than copied from anywhere.
- GNSS sentences are parsed by a small C NMEA parser in `common/`, which can be tested on the host with recorded sentences.

```c
// firmware/tracker/main/pin_config.h (illustrative; values come from the Heltec pin layout)
#ifndef PIN_CONFIG_H
#define PIN_CONFIG_H

// ============================================================================
// BUTTON PINS
// ============================================================================
#define SOS_BUTTON_PIN     /* external SOS button */
#define CANCEL_BUTTON_PIN  /* onboard user button */

// ============================================================================
// BUZZER PINS
// ============================================================================
#define BUZZER_PIN0        /* from the Heltec pin layout */

// ============================================================================
// MPU6050 PINS
// ============================================================================
#define MPU6050_SDA_PIN    /* from the Heltec pin layout */
#define MPU6050_SCL_PIN    /* from the Heltec pin layout */

// ============================================================================
// LORA (SX1262) PINS, fixed by the board
// ============================================================================
#define LORA_SCK_PIN       /* from the Heltec pin layout */
#define LORA_MISO_PIN      /* from the Heltec pin layout */
#define LORA_MOSI_PIN      /* from the Heltec pin layout */
#define LORA_NSS_PIN       /* from the Heltec pin layout */
#define LORA_DIO1_PIN      /* from the Heltec pin layout */
#define LORA_RST_PIN       /* from the Heltec pin layout */
#define LORA_BUSY_PIN      /* from the Heltec pin layout */

#endif // PIN_CONFIG_H
```

```yaml
# firmware/tracker/main/idf_component.yml (illustrative)
dependencies:
  idf: ">=5.5"
  # MPU-6050 driver: see "I2C driver for the MPU-6050" in section 8
  espressif/esp_lvgl_port: "^2.6.0"
  lvgl/lvgl: "^9.2.0"
  fl_common:
    path: ../../common
  # LCD panel driver for the tracker's TFT controller, chosen in Phase 2
  # RadioLib, pinned to an exact release
```

```
# firmware/tracker/sdkconfig.defaults (illustrative)
CONFIG_IDF_TARGET="esp32s3"
# CONFIG_FREERTOS_HZ: chosen during radio bring-up (see section 6)
CONFIG_LV_CONF_SKIP=y
CONFIG_LV_FONT_MONTSERRAT_12=y
```

Tasks on the tracker, keeping interrupt context to flag-setting only:

| Task | Period or trigger | Owns |
| --- | --- | --- |
| Inputs | Polls ISR flags every 10 ms | Debounce, press and hold classification |
| IMU | 50 Hz, `vTaskDelayUntil` | MPU-6050 reads, motion mode, man-down state machine |
| GNSS | UART events | NMEA parsing, latest fix |
| Radio | DIO1 interrupt flag and timers | TX queue, RX, relay, retries |
| App | Event queue from the tasks above | Status cadence, urgent events, commands, buzzer |
| LVGL | Started by `esp_lvgl_port` | Drawing; other tasks only touch LVGL inside `lvgl_port_lock` |

### D0 decision: hand-written spec, explicit codecs, test vectors as the contract

- `protocol/spec.md` is the human-readable source of truth for every byte.
- `firmware/common/` holds C11 code with explicit little-endian readers and writers and no ESP-IDF or FreeRTOS dependencies, so it builds both as an ESP-IDF component and on the host.
- `commandpost/` holds a matching Python codec built on `struct`.
- `protocol/test-vectors/*.json` is the executable contract: both test suites load the same vectors and must produce byte-identical output.
- Structs are never sent by `memcpy` of a packed struct, because padding and bit-field layout are compiler-defined.
- Functions return `esp_err_t`-compatible codes or `bool`, matching the error style of the rest of the firmware, without pulling in ESP-IDF headers.

```c
// firmware/common/include/fl/wire.h (illustrative shape only)
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct {
  uint8_t *buf;
  size_t cap;
  size_t len;
  bool ok;  // false once any write overflowed
} fl_writer_t;

void fl_writer_init(fl_writer_t *w, uint8_t *buf, size_t cap);
void fl_put_u8(fl_writer_t *w, uint8_t v);
void fl_put_u16(fl_writer_t *w, uint16_t v);  // little-endian
void fl_put_u32(fl_writer_t *w, uint32_t v);  // little-endian
void fl_put_i32(fl_writer_t *w, int32_t v);
void fl_put_bytes(fl_writer_t *w, const uint8_t *p, size_t n);

typedef struct { /* mirror of fl_writer_t, ok false on underrun */ } fl_reader_t;
```

```python
# commandpost/src/fireteam_link/protocol/status.py (illustrative shape only)
import struct

STATUS_BODY = struct.Struct("<IiiHBBHB")  # fix_time, lat, lon, speed, hdop, sats, battery_mv, flags
```

```cmake
# firmware/common/test/CMakeLists.txt (illustrative): host build, no ESP-IDF needed in CI
cmake_minimum_required(VERSION 3.16)
project(fl_common_tests C)
add_executable(fl_common_tests test_wire.c test_messages.c ../src/wire.c ../src/messages.c)
target_link_libraries(fl_common_tests unity)
add_test(NAME fl_common COMMAND fl_common_tests)
```

### D0 trade-offs (for reference)

| Aspect | Hand-written + vectors (chosen) | Schema + codegen |
| --- | --- | --- |
| Drift between C and Python | Caught by test vectors in CI, not prevented | Prevented by construction |
| Readability for reviewers | Codecs are plain code anyone can read | Generated code is harder to review and debug |
| Tooling to maintain | None beyond tests | A generator, its templates, and its own tests |
| Fit for a small, stable set of six message types | Good | Overhead outweighs the benefit at this size |
| Fit if message types grow a lot | Repetitive | Better |

## 4. D1: Packet layout

### Decision: fixed binary header, encrypted fixed-layout body, full GCM tag

All multi-byte integers are little-endian, matching the ESP32-S3 and Python `struct` `"<"`.

#### Common header (10 bytes)

| Offset | Size | Field | Covered by GCM | Meaning |
| --- | --- | --- | --- | --- |
| 0 | 1 | `ver_type` | AAD | High 3 bits: protocol version (1). Low 5 bits: message type. |
| 1 | 1 | `net_id` | AAD | Team network ID, so separate test networks never mix. |
| 2 | 1 | `src` | AAD | End-to-end origin. `0x00` is the command post, `0x01` to `0xFD` are trackers. |
| 3 | 1 | `dst` | AAD | End-to-end destination. `0xFF` is broadcast. |
| 4 | 4 | `counter` | AAD | Per-origin transmission counter, new for every attempt including retries. Nonce input. |
| 8 | 1 | `hop` | Not covered | Bits 0-1: `hop_count`. Bits 2-3: `hop_limit` (2). Bits 4-7: reserved, zero. |
| 9 | 1 | `last_hop` | Not covered | ID of the node that transmitted this copy (origin or relay). |

The Meshtastic baseline in Phase 12 runs on the same boards, so it is tested one after the other with Fireteam Link by reflashing, never at the same time.
`net_id` is therefore not needed to separate the two systems, but it stays in the header because it costs one byte and keeps separate test networks apart.

The body follows as ciphertext, then a 16-byte GCM tag.
`hop` and `last_hop` are outside the AAD because relays must change them without holding the origin's key; whether that is acceptable is a Security track decision (see [section 9](#9-dependencies-on-the-security-and-ordering-track)).

```
 0        1        2        3        4                 8        9        10            10+N      26+N
 +--------+--------+--------+--------+-----------------+--------+--------+-------------+---------+
 |ver|type| net_id |  src   |  dst   |  counter (LE)   |  hop   |last_hop| ciphertext  | GCM tag |
 +--------+--------+--------+--------+-----------------+--------+--------+-------------+---------+
 |<------------------ AAD (8 bytes) ---------------->|<- mutable ->|<-- N bytes -->|<-16 B ->|
```

#### Message types

| Type | Name | Direction | Body size | Total size |
| --- | --- | --- | --- | --- |
| `0x01` | `STATUS` | Tracker to CP | 19 | 45 |
| `0x02` | `SOS` | Tracker to CP | 16 | 42 |
| `0x03` | `MAN_DOWN` | Tracker to CP | 16 | 42 |
| `0x04` | `EVENT_ACK` | CP to tracker | 3 | 29 |
| `0x05` | `COMMAND` | CP to tracker | 4 + text (max 48) | 30 to 78 |
| `0x06` | `COMMAND_ACK` | Tracker to CP | 3 | 29 |

Relay metadata is not a separate message type.
It is the `hop` and `last_hop` header fields, which every message carries, so a relayed packet is byte-identical to the original apart from those two bytes.
Link diagnostics (RSSI, SNR) are added by the gateway in the serial frame, not on air.

#### Bodies (plaintext before encryption)

`STATUS` (19 bytes):

This plan first gave `STATUS` as 18 bytes (44 on air, 72 ms); its fields add up to 19, so the sizes and airtimes here were corrected during Phase 1 ([decision 0002](decisions/0002-packet-layout.md)).

| Field | Type | Encoding |
| --- | --- | --- |
| `fix_time` | u32 | GNSS UTC seconds since Unix epoch of the position sample, `0` when no fix |
| `lat_e7` | i32 | Latitude in 1e-7 degrees (about 1 cm) |
| `lon_e7` | i32 | Longitude in 1e-7 degrees |
| `speed_cms` | u16 | Ground speed in cm/s |
| `hdop_x10` | u8 | HDOP times 10, `0xFF` unknown |
| `sats` | u8 | Satellites used |
| `battery_mv` | u16 | Supply voltage in mV, `0` unavailable |
| `flags` | u8 | See status flags below |

Status flags:

| Bit | Name |
| --- | --- |
| 0 | `FIX_VALID` |
| 1 | `MOVING` (motion mode, also tells the Pi which cadence to expect) |
| 2 | `SOS_ACTIVE` |
| 3 | `MAN_DOWN_COUNTDOWN` |
| 4 | `MAN_DOWN_ACTIVE` |
| 5 | `LOW_BATTERY` |
| 6 | `RELAY_ENABLED` |
| 7 | `IMU_FAULT` (the MPU-6050 is not responding, so man-down detection is inactive) |

`IMU_FAULT` follows the reference example's rule that a missing or miswired sensor is reported rather than treated as fatal.
On the tracker that report must reach the Pi as well as the display, because a silent IMU failure would quietly disable man-down detection.

`SOS` and `MAN_DOWN` (16 bytes each, same layout):

| Field | Type | Encoding |
| --- | --- | --- |
| `event_id` | u16 | Logical event ID, stable across retries |
| `attempt` | u8 | 1 for the first transmission, incremented per retry (for evaluation logs) |
| `fix_time` | u32 | Last valid fix time, `0` if never fixed |
| `lat_e7` | i32 | Last valid latitude |
| `lon_e7` | i32 | Last valid longitude |
| `flags` | u8 | Same bits as `STATUS` |

Carrying the last known position in the event means an alert can be placed on the map even if the surrounding status reports are lost.

`EVENT_ACK` (3 bytes): `event_id` u16, `event_type` u8 (`0x02` or `0x03`).

`COMMAND` (4 + n bytes): `cmd_id` u16, `attempt` u8, `text_len` u8, then `text_len` bytes of printable ASCII (`0x20` to `0x7E`), at most 48.
One byte is one character, and LVGL's built-in fonts cover the whole range, so the tracker needs no custom font.
The Pi only ever sends this range; if a byte outside it arrives anyway, the tracker shows `?` in its place rather than trusting it.

`COMMAND_ACK` (3 bytes): `cmd_id` u16, `result` u8 (`0` accepted now, `1` duplicate of an already accepted command).

```c
// firmware/common/include/fl/messages.h (illustrative shape only)
#include <stddef.h>
#include <stdint.h>

typedef enum {
  FL_MSG_STATUS = 0x01,
  FL_MSG_SOS = 0x02,
  FL_MSG_MAN_DOWN = 0x03,
  FL_MSG_EVENT_ACK = 0x04,
  FL_MSG_COMMAND = 0x05,
  FL_MSG_COMMAND_ACK = 0x06,
} fl_msg_type_t;

#define FL_PROTOCOL_VERSION 1
#define FL_ADDR_COMMAND_POST 0x00
#define FL_ADDR_BROADCAST 0xFF
#define FL_HEADER_LEN 10
#define FL_TAG_LEN 16
#define FL_MAX_COMMAND_TEXT 48
#define FL_MAX_PACKET_LEN (FL_HEADER_LEN + 4 + FL_MAX_COMMAND_TEXT + FL_TAG_LEN) // 78

#define FL_FLAG_FIX_VALID (1u << 0)
#define FL_FLAG_MOVING (1u << 1)
#define FL_FLAG_SOS_ACTIVE (1u << 2)
#define FL_FLAG_MAN_DOWN_COUNTDOWN (1u << 3)
#define FL_FLAG_MAN_DOWN_ACTIVE (1u << 4)
#define FL_FLAG_LOW_BATTERY (1u << 5)
#define FL_FLAG_RELAY_ENABLED (1u << 6)
#define FL_FLAG_IMU_FAULT (1u << 7)

// In-memory view, never sent with memcpy.
typedef struct {
  uint8_t version;
  fl_msg_type_t type;
  uint8_t net_id, src, dst;
  uint32_t counter;
  uint8_t hop_count, hop_limit, last_hop;
} fl_header_t;

typedef struct {
  uint32_t fix_time;
  int32_t lat_e7, lon_e7;
  uint16_t speed_cms;
  uint8_t hdop_x10, sats;
  uint16_t battery_mv;
  uint8_t flags;
} fl_status_body_t;

typedef struct fl_key fl_key_t; // opaque; defined by the Security track

// Encodes header + body, encrypts the body with AES-GCM (mbedTLS), appends the tag.
// Returns the packet length, or 0 on any error.
size_t fl_encode_status(const fl_header_t *h, const fl_status_body_t *b,
                        const fl_key_t *key, uint8_t *out, size_t cap);
```

### Trade-offs (for reference)

| Aspect | Full layout (chosen) | Compact layout (8-byte tag, 2-byte counter, delta positions) |
| --- | --- | --- |
| `STATUS` airtime at SF9 / 500 kHz | about 77 ms | about 56 ms |
| Forgery resistance | 128-bit tag, standard GCM | 64-bit tag; acceptable per NIST SP 800-38D only with limits on forgery attempts |
| Counter lifetime | 4 billion transmissions, never wraps in practice | 65,536 transmissions, about 7.5 days at 10 s cadence; wrap handling needed |
| Position encoding | Absolute and self-contained, any single packet can be decoded | Depends on a reference packet; a lost reference corrupts positions |
| Complexity | Low | Higher in both firmware and ingest |
| Airtime budget | Already far below any limit with three trackers | Saves airtime that the system does not need |

The full layout is chosen because airtime is not the bottleneck at this team size (see [section 6](#6-d3-lora-settings)), and every byte saved by the compact layout costs robustness or security margin.

## 5. D2: Serial framing between gateway and Pi

### Decision: COBS-framed binary with CRC-16, gateway as a transparent radio modem

The gateway never decrypts or interprets packets.
Keys live only on the Pi and the trackers, so a lost or captured gateway exposes nothing.

Frame on the wire:

```
 COBS( frame_type:u8 | seq:u8 | payload:0..255 | crc16:u16 LE ) 0x00
```

- `0x00` delimits frames, and COBS guarantees it never appears inside one, so the receiver resynchronizes at the next delimiter after any corruption.
- CRC-16/CCITT-FALSE (polynomial `0x1021`, initial value `0xFFFF`) covers `frame_type`, `seq`, and `payload`.
- `seq` is a per-direction counter that lets each side log dropped frames.
- Maximum encoded frame: 262 bytes; both sides use a 512-byte receive buffer and discard oversize frames.

Frame types:

| Type | Name | Direction | Payload |
| --- | --- | --- | --- |
| `0x01` | `RADIO_RX` | Gateway to Pi | `rssi_dbm_x10` i16, `snr_db_x4` i8, `freq_err_hz` i32, `gw_uptime_ms` u32, raw LoRa packet |
| `0x02` | `RADIO_TX` | Pi to gateway | `tx_ref` u16, raw LoRa packet |
| `0x03` | `TX_RESULT` | Gateway to Pi | `tx_ref` u16, `status` u8 (ok, channel busy, queue full, too long, radio error), `airtime_ms` u16 |
| `0x04` | `HELLO` | Gateway to Pi | `boot_id` u32, firmware version, radio profile ID; sent at boot and on request |
| `0x05` | `HEARTBEAT` | Gateway to Pi | Counters: RX ok, RX CRC errors, TX ok, TX failed, serial errors, queue depth; every 5 s |
| `0x06` | `LOG` | Gateway to Pi | UTF-8 text |
| `0x07` | `HELLO_REQ` | Pi to gateway | Empty |

Behavior rules for the spec:

- All gateway diagnostics go out as `LOG` frames, because the port carries binary frames.
  The gateway keeps the reference example's `ESP_LOGx` calls and installs a hook with `esp_log_set_vprintf` that wraps each log line in a `LOG` frame, so no component can write raw text into the binary stream.
  ROM and bootloader output before `app_main` cannot be hooked; ingest ignores bytes until the first valid frame after a `HELLO`.
- A new `boot_id` tells ingest the gateway restarted, so it can resend pending downlinks.
- The gateway queues at most 8 pending `RADIO_TX` frames and answers every one with a `TX_RESULT`.
- Before each transmission the gateway runs channel activity detection and retries up to 3 times with a random 50 to 150 ms wait.
- LoRa packets that fail the PHY CRC are counted in `HEARTBEAT` and not forwarded.
- The Pi stamps receive time on arrival; `gw_uptime_ms` is only used to measure gateway-side latency in evaluation.
- Baud rate is 115200; Phase 2 confirms whether the V4 port is native USB CDC or a bridge chip, which this framing does not depend on.

```python
# commandpost ingest side (illustrative shape only)
import binascii
from cobs import cobs

def decode_frame(encoded: bytes) -> tuple[int, int, bytes] | None:
    raw = cobs.decode(encoded)
    body, crc = raw[:-2], int.from_bytes(raw[-2:], "little")
    if binascii.crc_hqx(body, 0xFFFF) != crc:
        return None  # counted and logged, never raised
    return body[0], body[1], body[2:]
```

```c
// firmware/common/include/fl/serial_frame.h (illustrative shape only)
typedef enum {
  FL_FRAME_RADIO_RX = 0x01,
  FL_FRAME_RADIO_TX = 0x02,
  FL_FRAME_TX_RESULT = 0x03,
  FL_FRAME_HELLO = 0x04,
  FL_FRAME_HEARTBEAT = 0x05,
  FL_FRAME_LOG = 0x06,
  FL_FRAME_HELLO_REQ = 0x07,
} fl_frame_type_t;

#define FL_FRAME_MAX_ENCODED 262
#define FL_FRAME_RX_BUF 512

typedef void (*fl_frame_handler_t)(fl_frame_type_t type, uint8_t seq,
                                   const uint8_t *payload, size_t len, void *ctx);

// Incremental decoder: feed bytes as they arrive, the handler runs once per valid frame.
typedef struct {
  uint8_t buf[FL_FRAME_RX_BUF];
  size_t len;
  fl_frame_handler_t handler;
  void *ctx;
  uint32_t crc_errors;
  uint32_t overflows;
} fl_frame_decoder_t;

void fl_frame_decoder_init(fl_frame_decoder_t *d, fl_frame_handler_t h, void *ctx);
void fl_frame_decoder_feed(fl_frame_decoder_t *d, const uint8_t *bytes, size_t n);

// Encodes and COBS-stuffs one frame including the trailing 0x00. Returns bytes written, 0 on error.
size_t fl_frame_encode(fl_frame_type_t type, uint8_t seq, const uint8_t *payload,
                       size_t len, uint8_t *out, size_t cap);
```

### Trade-offs (for reference)

| Aspect | COBS binary (chosen) | Text lines with hex payloads |
| --- | --- | --- |
| Debugging with `idf.py monitor` | Needs a small decoder script | Human-readable directly |
| Bytes per frame | About 1.02x payload | About 2.2x payload (hex) |
| Throughput need at 115200 baud | Far below capacity | Still far below capacity |
| Resynchronization | At every `0x00`, guaranteed | At every `\n`, guaranteed |
| Stray debug output | Corrupts a frame, caught by CRC | Ignored as an unparseable line |
| Parsing edge cases | Fixed-width fields, simple | String splitting, number parsing, escaping |
| Test vectors | Bytes compare exactly | Formatting choices (case, spacing) must be pinned down |

Text framing is genuinely easier to watch during bring-up.
Binary is chosen because the framing is shared with test vectors and must be exact, and a 20-line host-side decoder script (`tools/`) recovers most of the debugging convenience.

## 6. D3: LoRa settings

### Profile: `FL1`

| Setting | Value | Reason |
| --- | --- | --- |
| Frequency | 915.0 MHz, single channel | Center of the 902 to 928 MHz band, away from band edges |
| Bandwidth | 500 kHz | Short airtime and a wideband signal |
| Spreading factor | 9 | Large link margin at 300 m with short airtime |
| Coding rate | 4/5 | Lowest overhead; retries handle residual loss better than heavier FEC |
| Preamble | 8 symbols | RadioLib default, enough for continuous receivers |
| Sync word | `0x12` (private) | Keeps LoRaWAN (`0x34`) traffic out |
| Header and CRC | Explicit header, PHY CRC on | Variable lengths and early corruption rejection |
| TX power | 20 dBm at the antenna port on trackers and gateway | Well under the 30 dBm conducted limit and the boards' 28 dBm maximum, with large link margin at 300 m (see below) |
| Receiver mode | Continuous RX between transmissions on all nodes | Commands and relays arrive at any time |

Both the Wireless Tracker V2 and the WiFi LoRa 32 V4 have an RF front-end module after the SX1262 that can deliver up to 28 dBm.
RadioLib sets the SX1262's own output, so the setting that gives 20 dBm at the antenna port is lower by the front end's gain.
Phase 2 measures that gain on each board type, records the setting, and identifies any front-end control pins the firmware must drive.
Both boards are capped at the same 20 dBm so that links are symmetric.
An asymmetric link would deliver commands that the tracker can never acknowledge, which the outbox would then report as unconfirmed.

```cpp
// firmware/tracker/main/radio.cpp (illustrative only): RadioLib through its ESP-IDF HAL,
// exposed to the C code as radio_init() / radio_send() / radio_poll().
#include <RadioLib.h>
#include "EspHal.h"       // ESP-IDF HAL shipped with RadioLib's ESP-IDF example
#include "esp_log.h"
#include "pin_config.h"

static const char *TAG = "radio";

static EspHal hal(LORA_SCK_PIN, LORA_MISO_PIN, LORA_MOSI_PIN);
static SX1262 radio = new Module(&hal, LORA_NSS_PIN, LORA_DIO1_PIN, LORA_RST_PIN, LORA_BUSY_PIN);

extern "C" esp_err_t radio_init(void) {
  // begin(freq MHz, bw kHz, sf, cr denominator, sync word, power dBm, preamble, tcxo V, use LDO)
  // Pin RadioLib in idf_component.yml and confirm this signature and each board's
  // TCXO voltage during Phase 2 bring-up. Needs a 1000 Hz FreeRTOS tick or RADIOLIB_RELAX_RTOS_TICK.
  // TX_POWER_SX1262_DBM is the chip setting that gives 20 dBm at the antenna after the front end,
  // measured per board type in Phase 2.
  int16_t state = radio.begin(915.0, 500.0, 9, 5, RADIOLIB_SX126X_SYNC_WORD_PRIVATE, TX_POWER_SX1262_DBM, 8, 1.8, false);
  if (state == RADIOLIB_ERR_NONE) state = radio.setCRC(2);
  if (state == RADIOLIB_ERR_NONE) state = radio.explicitHeader();
  if (state != RADIOLIB_ERR_NONE) {
    ESP_LOGE(TAG, "SX1262 init failed: %d", state);
    return ESP_FAIL;
  }
  return ESP_OK;
}
```

The radio follows the same interrupt pattern as the reference example's button: the DIO1 handler only raises a flag, and the radio task reads the packet, because SPI transfers are not allowed in interrupt context.

### Airtime and link budget

Time on air from the Semtech SX126x formula (CRC on, explicit header, low data rate optimization off):

| Profile | `STATUS` (45 B) | Max `COMMAND` (78 B) | ACK (29 B) | Approx. sensitivity |
| --- | --- | --- | --- | --- |
| SF7 / 125 kHz | 92 ms | 139 ms | 67 ms | -124 dBm |
| SF9 / 125 kHz | 308 ms | 452 ms | 226 ms | -129 dBm |
| SF10 / 125 kHz | 575 ms | 821 ms | 412 ms | -132 dBm |
| **SF9 / 500 kHz (FL1)** | **77 ms** | **113 ms** | **57 ms** | **-123 dBm** |
| SF10 / 500 kHz | 144 ms | 205 ms | 103 ms | -126 dBm |

Sensitivities are approximate datasheet figures and must be confirmed with a range check in Phase 2.

Link budget for FL1 at 300 m: free-space path loss at 915 MHz is about 81 dB.
With 20 dBm transmit power and roughly 0 dBi effective antenna gain on each side, the received level is about -61 dBm, leaving about 60 dB of margin for body blocking, ground proximity, and foliage.
The same margin covers about 1 km before free-space loss alone (about 92 dB) cuts into it seriously.

Channel load: three trackers at a 10 s cadence with 77 ms packets occupy about 2.3% of airtime, and relays at most double that.
Pure ALOHA collision probability at this load is a few percent per packet, which retries for urgent traffic absorb.

### Trade-offs (for reference)

| Aspect | SF9 / 500 kHz (chosen) | SF9 / 125 kHz |
| --- | --- | --- |
| Sensitivity | About -123 dBm | About -129 dBm (6 dB better, about 2x free-space range) |
| `STATUS` airtime | 77 ms | 308 ms |
| Longest `COMMAND` airtime | 113 ms | 452 ms, above a 400 ms dwell limit; text would have to drop to about 36 bytes |
| Relayed SOS latency budget | Comfortable | Each hop adds about 0.3 s on air plus relay delay; still under 6 s, with less room for retries |
| Collision exposure | Low | 4x higher at the same traffic |
| Battery cost per transmission | Low | 4x higher TX energy |
| Channel plan | Wideband single channel | Narrowband single channel; US rules for narrow channels expect frequency hopping at full power |
| Range need of the evaluation | 300 m is met with large margin | Margin not needed |

## 7. D4: Retry, backoff, and jitter

### Values

All random values are uniform and drawn from the ESP32 hardware RNG (`esp_random()`), seeded independently on every node.

| Traffic | Initial send | Retry schedule | Jitter | Stop condition |
| --- | --- | --- | --- | --- |
| `STATUS`, moving | Every 10 s | None, the next report supersedes | ±1 s (±10%) | Never stops |
| `STATUS`, still | Every 60 s | None | ±6 s (±10%) | Never stops |
| `STATUS`, mode change | Immediately on still to moving, and when SOS or man-down state changes | None | 0 to 500 ms | Not applicable |
| `SOS`, `MAN_DOWN` | Immediately, after channel activity detection | Waits of 2, 4, 8, then 15 s repeating | ±25% of each wait | Matching `EVENT_ACK` |
| `COMMAND` (Pi outbox) | When submitted; multiple recipients staggered by 300 ms | Waits of 3, 6, 12, 24, then 30 s, at most 8 attempts (2.25 min of waits plus jitter) | ±20% of each wait | Matching `COMMAND_ACK`, or record unconfirmed |
| `EVENT_ACK`, `COMMAND_ACK` | Once per received copy, including duplicates | None, the sender's retry triggers a new ACK | 0 to 200 ms | Not applicable |
| Relay rebroadcast | After a random wait, then channel activity detection | None, relays send once | 100 to 400 ms | Seen-cache hit or `hop_count == hop_limit` |

Why these numbers:

- **Urgent first wait of 2 s:** a relayed round trip is about 72 ms up, up to 400 ms relay wait, 72 ms on, Pi processing about 100 ms, and the same back, roughly 1.2 s.
  2 s avoids retrying before an ACK could possibly arrive, and a single lost first attempt still reaches the Pi in about 2 s, inside the 3 s direct latency target.
- **Urgent retries never stop:** the proposal says urgent events retry until acknowledged; capping the wait at 15 s keeps a tracker that is out of range from flooding the channel when it returns.
- **Command limit of 8 attempts:** gives a wearer who is briefly out of range about 2.25 min to come back (first written as 2.5 min; corrected in [decision 0005](decisions/0005-retry-timing.md)) before the operator sees "unconfirmed".
- **Status jitter of ±10%:** prevents trackers that booted together from colliding on every report.
  The Pi's communications-loss threshold becomes `3 × interval × 1.1 + 2 s`, using the cadence implied by the last `MOVING` flag.
- **Every attempt uses a new `counter`:** so retries are new transmissions for relay seen caches, while `event_id` and `cmd_id` keep the logical identity, as the proposal requires.

```c
// firmware/common/include/fl/timing.h (illustrative shape only)
#define FL_STATUS_MOVING_MS 10000
#define FL_STATUS_STILL_MS 60000
#define FL_STATUS_JITTER_PCT 10

#define FL_URGENT_JITTER_PCT 25
static const uint32_t FL_URGENT_WAITS_MS[] = {2000, 4000, 8000, 15000}; // last value repeats

#define FL_RELAY_DELAY_MIN_MS 100
#define FL_RELAY_DELAY_MAX_MS 400
#define FL_HOP_LIMIT 2
#define FL_SEEN_CACHE_TTL_MS 30000
#define FL_SEEN_CACHE_ENTRIES 32 // keyed by (src, counter)

// Pure function: the caller passes esp_random() on the device and a fixed value in host tests.
uint32_t fl_next_urgent_wait_ms(uint8_t attempt, uint32_t random_word);
```

On the device, deadlines are kept as `esp_timer_get_time()` timestamps in the app task, the same clock the reference example uses, and the task sleeps with `vTaskDelay` until the next deadline or event.

```python
# commandpost outbox constants (illustrative shape only)
COMMAND_WAITS_S = (3, 6, 12, 24, 30, 30, 30)  # waits after attempts 1..7; attempt 8 is the last
COMMAND_JITTER = 0.20
COMMAND_STAGGER_S = 0.3
```

### Trade-offs (for reference)

| Aspect | Fixed random relay wait, endless urgent retries (chosen) | SNR-ordered relay with cancel-on-overhear, urgent retries stopped after 10 minutes |
| --- | --- | --- |
| Duplicate relays | Every eligible tracker relays once; with three trackers at most two extra copies | Fewer duplicates, since later relays cancel |
| Relay path quality | Random | Favors the relay that extends range most |
| Implementation and test effort | Small; matches "rebroadcast once" literally | Needs SNR-to-delay mapping and cancel-on-overhear logic |
| Value at three trackers | Sufficient | Matters more for larger teams |
| Urgent delivery guarantee | Matches the proposal exactly | Relies on status flags after 10 minutes, which arrive less reliably |
| Channel use during a long outage | One 72 ms packet every 15 s | Lower after the time box |

## 8. D5: Cancel input, message presentation, and man-down rearming

The Wireless Tracker V2 has an onboard user button and a small color TFT display.
Pin numbers come from Heltec's V2 pin map and schematic, not from Wireless Tracker V1.1 references, because the V2 changed the LoRa GPIO routing and the header footprint.
SOS and the buzzer are external parts; Phase 2 documents the exact pins and the TFT's controller.
Button handling, IMU reads, and display updates follow the code style of the reference example in `firmware/examples/button_triggered_imu_reading/`.

### Decision: two buttons, display plus buzzer, rearm by deliberate wearer action

#### Inputs

| Input | Hardware | Action | Effect |
| --- | --- | --- | --- |
| SOS | External, large, recessed or guarded button | Hold 1.5 s | Sends `SOS` and confirms with a long buzzer tone |
| Cancel / acknowledge | Onboard user button | Short press during countdown | Cancels the man-down countdown and resumes monitoring |
| Cancel / acknowledge | Onboard user button | Short press otherwise | Shows the last received message |
| Cancel / acknowledge | Onboard user button | Hold 3 s while man-down or SOS is active | Wearer clears the active alarm ("I am OK"); if both are active, both clear |

- The onboard user button is reachable when the tracker is worn, so cancel needs no external button.
- The SOS hold time prevents accidental activation by bumping; 1.5 s is short enough for a conscious wearer under stress.
- SOS is cleared the same way as man-down: holding the user button for 3 s sends an immediate `STATUS` with `SOS_ACTIVE` cleared, which ends the SOS alert on the dashboard and stops any remaining SOS retries.
  Operators never clear alerts on the dashboard, so the wearer's hold is the only way an SOS ends.
- An SOS press during a man-down countdown sends `SOS` and ends the countdown, because the wearer is evidently conscious and needs help.
- Hold actions fire when the threshold is reached, not on release, so a wearer who keeps holding still gets the SOS.

#### Input handling

Each button follows the reference example's pattern, extended from one button to two and from "press" to "short press or hold":

1. The pin uses the internal pull-up and a falling-edge interrupt (`GPIO_INTR_NEGEDGE`).
2. The ISR is in IRAM and only sets that button's `volatile bool` flag, because waiting on other tasks is illegal in interrupt context.
3. The input task polls the flags every 10 ms (`POLL_MS`).
4. After a 20 ms debounce (`DEBOUNCE_MS`) it re-reads the level and trusts the level, not the edge, so a noise spike is not taken for a press.
5. While the button stays down it measures the hold time with `esp_timer_get_time()` and reports a hold as soon as the threshold is reached.
6. It waits for release plus another 20 ms, then clears the flag, so bounce edges raised in the meantime are absorbed and one press is one action.
7. The result is posted to the app task's queue; the input task never touches the radio or LVGL directly.

```c
// firmware/tracker/main/inputs.c (illustrative shape only)
#define POLL_MS 10
#define DEBOUNCE_MS 20
#define BUTTON_PRESSED_LEVEL 0 // wired to GND with the internal pull-up
#define SOS_HOLD_MS 1500
#define CANCEL_HOLD_MS 3000

typedef enum { BUTTON_SOS = 0, BUTTON_CANCEL, BUTTON_COUNT } button_id_t;
typedef enum { PRESS_SHORT, PRESS_HELD } press_kind_t;

static const gpio_num_t button_pins[BUTTON_COUNT] = {SOS_BUTTON_PIN, CANCEL_BUTTON_PIN};
static const uint32_t hold_ms[BUTTON_COUNT] = {SOS_HOLD_MS, CANCEL_HOLD_MS};

// Set by the ISR, polled and cleared by input_task.
static volatile bool press_flags[BUTTON_COUNT];

static void IRAM_ATTR button_isr_handler(void *arg) {
  press_flags[(uintptr_t)arg] = true;
}

static void input_task(void *arg) {
  for (;;) {
    for (int id = 0; id < BUTTON_COUNT; id++) {
      if (!press_flags[id]) {
        continue;
      }
      vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_MS));
      if (gpio_get_level(button_pins[id]) == BUTTON_PRESSED_LEVEL) {
        int64_t start_us = esp_timer_get_time();
        bool held = false;
        while (gpio_get_level(button_pins[id]) == BUTTON_PRESSED_LEVEL) {
          if (!held && esp_timer_get_time() - start_us >= hold_ms[id] * 1000LL) {
            held = true;
            post_input_event(id, PRESS_HELD); // fires while still held
          }
          vTaskDelay(pdMS_TO_TICKS(POLL_MS));
        }
        if (!held) {
          post_input_event(id, PRESS_SHORT); // SOS ignores short presses
        }
        vTaskDelay(pdMS_TO_TICKS(DEBOUNCE_MS));
      }
      press_flags[id] = false;
    }
    vTaskDelay(pdMS_TO_TICKS(POLL_MS));
  }
}

void inputs_init(void) {
  for (int id = 0; id < BUTTON_COUNT; id++) {
    gpio_config_t cfg = {
        .pin_bit_mask = 1ULL << button_pins[id],
        .mode = GPIO_MODE_INPUT,
        .pull_up_en = GPIO_PULLUP_ENABLE,
        .pull_down_en = GPIO_PULLDOWN_DISABLE,
        .intr_type = GPIO_INTR_NEGEDGE,
    };
    ESP_ERROR_CHECK(gpio_config(&cfg));
  }
  ESP_ERROR_CHECK(gpio_install_isr_service(0)); // once per app, shared with the radio DIO1 handler
  for (int id = 0; id < BUTTON_COUNT; id++) {
    ESP_ERROR_CHECK(gpio_isr_handler_add(button_pins[id], button_isr_handler, (void *)(uintptr_t)id));
  }
}
```

The 10 ms poll adds at most 10 ms to an SOS, which is negligible against the 1.5 s hold and the 3 s latency target.

#### Message presentation

- On a new `COMMAND`, the tracker sends `COMMAND_ACK` immediately on acceptance, as the proposal defines acknowledgment as acceptance, not reading.
- The buzzer plays two short chirps, clearly different from the countdown's continuous pattern.
- The display wakes and shows the message for 30 s, then turns the backlight off to save power.
- The tracker keeps the last 5 messages in RAM; a short press of the user button re-shows the most recent one.
- Display priority, highest first: man-down countdown, man-down or SOS active, new message, idle status (fix, battery, link).
  A message that arrives during a countdown is queued and shown after it ends.

The display uses the reference example's stack and layout: LVGL through `esp_lvgl_port` on an `esp_lcd` panel, with three main rows and a muted status line underneath.

| Screen | Row 1 | Row 2 | Row 3 | Status line |
| --- | --- | --- | --- | --- |
| Idle | `Fix 3D  11 sats` | `Batt 4.01 V` | `Link ok  12 s ago` | `Fireteam Link  •  T2` |
| Message | Message text, wrapped across the three rows (48 characters fit in about 22 characters per row) | | | `From CP  •  2 min ago` |
| Countdown | `MAN DOWN?` | `Sending in 12 s` | `Press to cancel` | `Hold SOS to call for help` |
| Alarm active | `MAN DOWN SENT` | `ACK received` or `Waiting for ACK` | `Hold 3 s if OK` | `Attempt 4` |

- Fonts, margins, and row spacing are chosen for the tracker's TFT (about 160 by 80) during bring-up, and the fonts are enabled in `sdkconfig.defaults`.
- Text with numbers is formatted with `snprintf` and handed to `lv_label_set_text`, never `lv_label_set_text_fmt`, because LVGL's own formatter has no float support.
- Every LVGL call happens inside `lvgl_port_lock` and `lvgl_port_unlock`.
- On an error, the last good screen stays visible and the reason goes on the status line, as `show_error` does in the reference example.

```c
// firmware/tracker/main/display.c (illustrative shape only)
#define ROW_COUNT 3
static lv_obj_t *row_labels[ROW_COUNT];
static lv_obj_t *status_label;

void display_show_message(const char *text, uint32_t age_s) {
  char status[STATUS_LEN];
  snprintf(status, sizeof(status), "From CP  •  %" PRIu32 " min ago", age_s / 60);

  lvgl_port_lock(0);
  lv_label_set_long_mode(row_labels[0], LV_LABEL_LONG_WRAP); // first row spans all three
  lv_label_set_text(row_labels[0], text);
  lv_label_set_text(row_labels[1], "");
  lv_label_set_text(row_labels[2], "");
  lv_label_set_text(status_label, status);
  lvgl_port_unlock();

  display_backlight_on_for_ms(30000);
}
```

#### IMU sampling

The IMU module uses `espressif/mpu6050`, as the stack specifies, with the reference example's `mpu6050_create`, `mpu6050_config`, and `mpu6050_wake_up` sequence and its non-fatal error handling.
The difference is the trigger: the reference example reads once per button press, while man-down detection needs a continuous 50 Hz stream, so a dedicated task reads on a fixed period.
Bus pins, bus speed, and full-scale ranges are set from the Heltec pin layout and the Phase 2 bring-up.

```c
// firmware/tracker/main/imu.c (illustrative shape only)
#define IMU_PERIOD_MS 20 // 50 Hz
#define IMU_FAULT_AFTER 25 // consecutive failed reads; see the I2C section for slow failures

static void imu_task(void *arg) {
  TickType_t last_wake = xTaskGetTickCount();
  uint32_t failures = 0;

  for (;;) {
    mpu6050_acce_value_t acce;
    mpu6050_gyro_value_t gyro;

    esp_err_t ret = mpu6050_get_acce(mpu6050_dev, &acce);
    if (ret == ESP_OK) {
      ret = mpu6050_get_gyro(mpu6050_dev, &gyro);
    }

    if (ret != ESP_OK) {
      if (++failures == IMU_FAULT_AFTER) {
        ESP_LOGE(TAG, "MPU-6050 not responding: %s", esp_err_to_name(ret));
        app_set_imu_fault(true); // sets FL_FLAG_IMU_FAULT and shows the error on the status line
      }
    } else {
      if (failures >= IMU_FAULT_AFTER) {
        app_set_imu_fault(false);
      }
      failures = 0;
      fl_imu_sample_t s = {
          .ax = acce.acce_x, .ay = acce.acce_y, .az = acce.acce_z,
          .gx = gyro.gyro_x, .gy = gyro.gyro_y, .gz = gyro.gyro_z,
          .t_us = esp_timer_get_time(),
      };
      app_post_imu_sample(&s); // feeds the motion-mode filter and man_down_step()
    }
    vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(IMU_PERIOD_MS));
  }
}
```

- The sample is copied into a plain `fl_imu_sample_t`, so the man-down logic in `common/` does not depend on the component's types and can be tested on the host with recorded data.
- Everything outside `imu.c` sees only `fl_imu_sample_t` and an `imu_init()` that returns `esp_err_t`, so the driver underneath can change without touching the detector, the app task, or the tests.

#### I2C driver for the MPU-6050

`espressif/mpu6050` is built on ESP-IDF's legacy I2C driver, and that has consequences for the whole tracker image, not just the IMU.

**Two I2C drivers in ESP-IDF.**
ESP-IDF has two I2C master APIs.
The legacy driver (`driver/i2c.h`) configures a port with `i2c_param_config` and `i2c_driver_install`, then builds each transfer as a command list (`i2c_cmd_link_create`, `i2c_master_write_byte`, `i2c_master_cmd_begin`).
The new driver (`driver/i2c_master.h`), introduced in v5.2, creates a bus handle with `i2c_new_master_bus`, attaches devices with `i2c_master_bus_add_device`, and transfers with calls such as `i2c_master_transmit_receive`.

**The legacy driver is being retired.**
It is deprecated in v5.x and prints a warning at every boot.
The v6.0 migration guide marks it end-of-life, with no timely bug fixes or security patches, and schedules its removal for v7.0.
The latest `espressif/mpu6050` release (1.2.1, December 2025) still uses it; its `mpu6050.c` is unchanged from 1.2.0, and `mpu6050_create` takes an `i2c_port_t`, not a bus handle, so the public API itself is tied to the legacy driver.

**The two drivers cannot run in the same application.**
The legacy driver registers a startup constructor, `check_i2c_driver_conflict` in `components/driver/i2c/i2c.c`.
If any object file from the new driver is linked in, it logs `CONFLICT! driver_ng is not allowed to be used with this old driver` and calls `abort()`.
This has three practical effects:

- **One driver for the whole tracker.** Every I2C user in the tracker image must use the legacy driver: our own code and every third-party component.
  The linker only pulls in code that is actually called, so the conflict appears only when something calls the new API, which is why the reference example could combine `espressif/mpu6050` with `esp_lcd` and LVGL without trouble.
- **Components built on the new driver are excluded.** Newer registry components, such as other sensor drivers, fuel gauges, touch controllers, I2C displays created through `esp_lcd` with a bus handle, and board support packages, are increasingly built on `i2c_master`.
  If the Heltec pin layout shows another I2C device on the tracker, or one is added later, its driver has to be legacy-based or written by hand.
- **The failure is invisible at build time.** The image compiles and links cleanly, then aborts on every boot, so the board boot-loops.
  That would surface during a bench test or, worse, after an unrelated dependency update.

ESP-IDF offers `CONFIG_I2C_SKIP_LEGACY_CONFLICT_CHECK` to disable the check.
That only hides the problem: both drivers would then manage the same I2C hardware without coordinating, so this plan never enables it.

**Smaller issues with the component.**

- Each transfer waits up to 1000 ms (`i2c_master_cmd_begin(..., 1000 / portTICK_PERIOD_MS)`).
  A sensor that is missing fails fast with a NACK, but a bus held low by a damaged or half-connected sensor blocks every read for a second, so 25 failed reads would take about 25 s before `IMU_FAULT` is raised instead of 0.5 s.
  `imu_task` must therefore count elapsed time, not just failed reads.
- Acceleration and rotation are read in two separate transactions, so the pair can come from different internal samples.
  At 50 Hz this skew is far smaller than anything the detector looks at, so it is noted but not a problem.

**Scope.**
The concern is limited to the tracker, and it applies there in full: the Wireless Tracker has onboard I2C peripherals besides the MPU-6050, so their drivers fall under the same rule.
Which peripherals they are, and whether they share a bus with the MPU-6050, comes from the Heltec pin layout.
The gateway does not link the MPU-6050 component, so it is free to use the new driver, for example for its display.

##### Decision: keep `espressif/mpu6050`, contain the legacy driver, guard it in CI

- Use `espressif/mpu6050` as the stack specifies, pinned with `==` in `idf_component.yml`, and keep ESP-IDF on the v5.5 line, where the legacy driver is deprecated but supported.
- Make "legacy I2C only" an explicit rule for the tracker in `firmware/CLAUDE.md`, and check every new tracker component against it before adding it.
- Add a CI step after the tracker build that fails if the firmware ELF defines `i2c_acquire_bus_handle`, the function the new driver brings in and the one the conflict check looks for, so the boot-time abort becomes a build-time error.
  The symbol table is used rather than the linker map, because the map also lists the legacy driver's weak reference to that name and would report a false positive.
- Every onboard I2C peripheral the firmware uses gets a driver on the legacy API, either a legacy-based component or a small hand-written one.
- Keep the legacy driver in one place: `i2c_bus.c` configures and installs each I2C port once (`i2c_param_config`, `i2c_driver_install`), and `imu.c` and the other device files only issue transfers on the port they are given.
  The MPU-6050 component already takes a port number rather than installing the driver itself, so it fits this split.
  Moving to the new driver later is then a change to `i2c_bus.c` and the device files, not to the detector, the app task, or the tests.
- Bound read time in `imu_task` by elapsed time, as described above.

```yaml
# .github/workflows/ci.yml, tracker only (illustrative)
- name: Check that the tracker links only the legacy I2C driver
  if: matrix.project == 'tracker'
  run: |
    . "$IDF_PATH/export.sh"
    if xtensa-esp32s3-elf-nm tracker/build/fireteam_tracker.elf | grep -qE ' [Tt] i2c_acquire_bus_handle$'; then
      echo "The new I2C driver is linked; it aborts at boot next to espressif/mpu6050" >&2
      exit 1
    fi
```

##### Trade-offs (for reference)

| Aspect | `espressif/mpu6050` with guards (chosen) | Own MPU-6050 driver on `i2c_master` |
| --- | --- | --- |
| Agreement with the stack in the proposal | Matches | Replaces a listed component |
| Code to write and test | None for register access | About 150 lines plus host tests for the conversion |
| Other I2C components on the tracker | Must be legacy-based or hand-written | Any modern component works |
| ESP-IDF upgrade path | Blocked at v7.0; warnings and no timely fixes from v6.0 | Unaffected |
| Detection of a driver conflict | CI symbol check, otherwise a boot loop | No conflict possible |
| Read timeout | 1000 ms per transaction, fixed in the component | Chosen per call, for example 10 ms |
| Sample consistency | Acceleration and rotation in two transactions | One 14-byte burst |
| Data-ready interrupt and complementary filter helpers | Provided by the component | Must be written if needed |

Because the tracker has other I2C peripherals, the main cost of this decision is the "Other I2C components on the tracker" row: each of their drivers must be legacy-based or written by hand on the legacy API.
That cost is accepted, and the CI symbol check catches any component that brings in the new driver.

#### Man-down state machine and rearming

```
              impact >= threshold
 MONITORING ─────────────────────────► IMPACT_SEEN
     ▲                                     │ orientation change >= threshold within 2 s
     │                                     ▼             movement detected
     │                               STILLNESS_CHECK ────────────────► MONITORING
     │                                     │ 30 s of stillness
     │       cancel short press            ▼
     ├──────────────────────────────── COUNTDOWN (15 s, buzzer)
     │                                     │ expiry
     │                                     ▼
     │   cancel held 3 s, then 10 s   ALARM_ACTIVE ── sends MAN_DOWN, retries until EVENT_ACK,
     └─────── cool-down ─────────────  (latched)       MAN_DOWN_ACTIVE flag set in every STATUS
```

- `ALARM_ACTIVE` is latched: movement alone never clears it, because a casualty may be carried or dragged.
- Clearing requires the wearer to hold the user button for 3 s, which sends an immediate `STATUS` with `MAN_DOWN_ACTIVE` cleared, so the Pi sees the change.
- A 10 s cool-down after clearing avoids re-triggering from the motion of getting up, while keeping the window in which a second fall is missed short.
- While `IMU_FAULT` is set, the state machine stays in `MONITORING` and cannot trigger, and the Pi is told through the status flag.

```c
// firmware/common/include/fl/man_down.h (illustrative shape only)
typedef enum {
  MD_MONITORING,
  MD_IMPACT_SEEN,
  MD_STILLNESS_CHECK,
  MD_COUNTDOWN,
  MD_ALARM_ACTIVE,
  MD_COOL_DOWN,
} fl_man_down_state_t;

typedef struct {
  float ax, ay, az; // g, copied from mpu6050_acce_value_t
  float gx, gy, gz; // °/s, copied from mpu6050_gyro_value_t
  int64_t t_us;     // esp_timer_get_time() at the read
} fl_imu_sample_t;

typedef struct {
  bool cancel_short, cancel_held, sos_held;
} fl_man_down_inputs_t;

typedef struct { /* filter windows, timers, pre-impact gravity vector */ } fl_man_down_ctx_t;

// Pure transition function: no I/O, so every transition is unit-testable on the host.
fl_man_down_state_t fl_man_down_step(fl_man_down_state_t s, const fl_imu_sample_t *sample,
                                     const fl_man_down_inputs_t *in, fl_man_down_ctx_t *ctx);
```

#### Provisional detector and motion-mode values (tuned in Phase 11)

| Parameter | Starting value |
| --- | --- |
| Accelerometer full scale | To be chosen in Phase 2; a range that clips fall peaks would distort Phase 11 features |
| Gyroscope full scale | To be chosen in Phase 2 |
| Sample rate | 50 Hz |
| Impact threshold | Peak `|a|` of at least 2.5 g |
| Orientation change | At least 60° between the 1 s mean gravity vector before impact and the 2 s mean after |
| Stillness | Standard deviation of `|a|` below 0.05 g and gyro rate below 10 °/s, sustained 30 s |
| Motion mode "moving" | GNSS speed above 0.7 m/s, or standard deviation of `|a|` above 0.08 g over 5 s |
| Motion mode "still" | Both conditions false for 20 s (hysteresis against flapping) |

- Orientation change uses mean gravity vectors rather than the component's `mpu6050_complimentory_filter`, because a pure function of recorded samples is easier to test and tune; the filter remains an option if the gravity-vector approach proves noisy.

#### Input and sampling mechanism: trade-offs (for reference)

The decision above uses the reference example's mechanism: ISR flags polled every 10 ms for buttons, and a fixed-period task for the IMU.

| Aspect | Polled flags and fixed-period IMU task (chosen) | Task notifications and IMU data-ready interrupt |
| --- | --- | --- |
| Matches the reference example's style | Yes | Different pattern |
| Button latency | Up to 10 ms extra | Immediate |
| CPU wakeups | 100 per second for the input task | Only on events |
| IMU timing | Set by the FreeRTOS tick, so jitter is one tick period (1 ms at 1000 Hz, 10 ms at 100 Hz) | Set by the sensor's own sample clock |
| Wiring | No extra wire | MPU-6050 INT needs a free GPIO |
| Debugging | Simple to step through and log | Harder: ISR ordering and missed notifications |
| Power impact | Negligible; the tracker never sleeps because the radio listens continuously | Would matter only if light sleep were used |

### Trade-offs (for reference)

| Aspect | Two buttons, display, latched alarm (chosen) | One button, buzzer-only presets, auto-rearm |
| --- | --- | --- |
| Accidental SOS or cancel | Separate controls; a cancel press can never send SOS | One button with overloaded gestures; a panicked press can be misread |
| Parts and wiring | One extra external button | Fewest parts |
| Message expressiveness | Free text up to 48 bytes | A handful of fixed meanings |
| Packet size and airtime | `COMMAND` up to 78 bytes | `COMMAND` is 30 bytes |
| Wearer attention needed | Must glance at the screen | Patterns can be recognized without looking, but must be memorized |
| Power | Backlight on for 30 s per message | Lowest |
| False clearing of man-down | Only by deliberate wearer action | A carried casualty can clear their own alarm |
| Alarm fatigue | Wearer must remember to clear after a false alarm | Clears itself |
| Reuse of the reference example | Display stack, layout, and helpers carry over | Only the button and IMU code carry over |
| Firmware footprint | LVGL, the panel driver, and draw buffers in RAM | No LVGL; smaller image and more free RAM |

## 9. Dependencies on the Security and ordering track

This plan assumes the following and must be revisited if the Security and ordering decisions differ.

| Assumption in this plan | Security and ordering milestone that owns it |
| --- | --- |
| AES-GCM with a 12-byte nonce built from `src`, a direction bit, and `counter`, so the 4-byte `counter` is enough | Nonce and counter handling |
| One key per tracker, shared only with the Pi; relays cannot decrypt or authenticate what they forward | Key provisioning and identity |
| `hop` and `last_hop` are not authenticated; a forged `hop` can at most cause one extra rebroadcast, because the seen cache is keyed by `(src, counter)` | Relay metadata protection |
| Counters persist across restarts, for example by reserving blocks in NVS so flash is not written on every packet | Nonce and counter handling |
| `event_id` and `cmd_id` are 16-bit and unique per origin within the Pi's duplicate window | Logical message ID scheme |
| `fix_time` in `STATUS` lets the Pi order delayed samples by sample time rather than arrival | Ordering of delayed position samples |

Because relays cannot authenticate traffic, a relay will forward any packet with the right `net_id`; the seen cache and hop limit bound the amplification, and the Pi still rejects everything that fails authentication.

## 10. How the decisions will be validated

| Decision | Validation |
| --- | --- |
| D0, D1 | Test vectors for every message type, plus negative vectors (wrong tag, truncated body, unknown type, wrong version), pass in both the host-built Unity tests of `firmware/common/` (CMake and `ctest`) and pytest in CI |
| D2 | Frame vectors including corrupted CRC, missing delimiter, oversize frame, and a `0x00`-heavy payload; ingest fuzzed with random bytes must never raise |
| D3 | Phase 2 bench check of the RadioLib time-on-air against the table; range walk at 300 m logs RSSI and SNR via `RADIO_RX` |
| D4 | Host tests of the wait functions with a fake RNG; bench test measures SOS-to-ACK time direct and relayed |
| D5 | Host tests of every man-down transition, fed with recorded `fl_imu_sample_t` streams; bench check of debounce, hold timing, `IMU_FAULT` on an unplugged sensor, and display priority |

Test vector shape (values are produced by a reference encoder, not written by hand):

```json
{
  "name": "status_moving_valid_fix",
  "kind": "packet",
  "key_hex": "<test-only key>",
  "header": { "version": 1, "type": "STATUS", "net_id": 1, "src": 2, "dst": 0,
              "counter": 4096, "hop_count": 0, "hop_limit": 2, "last_hop": 2 },
  "body": { "fix_time": 1794787200, "lat_e7": 405000000, "lon_e7": -740000000,
            "speed_cms": 140, "hdop_x10": 9, "sats": 11, "battery_mv": 4012,
            "flags": ["FIX_VALID", "MOVING", "RELAY_ENABLED"] },
  "packet_hex": "<generated>"
}
```

## 11. Work breakdown

Each step is a separate PR on its own branch, following `.github/pull_request_template.md`.

1. Write decision records `0001` to `0006` in `docs/decisions/` from the decisions in this plan.
2. Add the host-built tests for `firmware/common/` to the `firmware` CI job, and the I2C driver symbol check from section 8.
3. Write `protocol/spec.md` covering packet layout, serial framing, the `FL1` radio profile, and timing constants.
4. Generate the test vectors in `protocol/test-vectors/` once the Security track fixes the nonce construction.
5. Tick the five "Radio and firmware" milestones in `docs/plan.md` in the PR that merges the spec.

Steps 1 to 3 can proceed in parallel with the Security and ordering track; step 4 waits on it.

## 12. Open questions

- Which onboard I2C peripherals does the firmware use, and do they share a bus with the MPU-6050? This waits on the Heltec pin layout and sets the contents of `i2c_bus.c`.
