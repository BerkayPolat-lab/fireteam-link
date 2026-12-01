# Fireteam Link Protocol Specification

This document is the human-readable source of truth for every byte, frame, topic, and timing value exchanged between the trackers, the gateway, the Pi services, and the dashboard.
It implements the Phase 1 decision records in [`docs/decisions/`](../docs/decisions/README.md).
The executable form is the Python reference in [`commandpost/src/fireteam_link/protocol/`](../commandpost/src/fireteam_link/protocol/__init__.py), which generates the shared [test vectors](#13-test-vectors).
Every fixed value is listed in [Appendix A](#appendix-a-constants) and in the machine-readable [`constants.json`](constants.json), and a conformance test fails if the two disagree.

## Contents

1. [Conventions](#1-conventions)
2. [Addressing and identity](#2-addressing-and-identity)
3. [Packet layout](#3-packet-layout)
4. [Security](#4-security)
5. [Relay rules](#5-relay-rules)
6. [Serial framing](#6-serial-framing)
7. [Radio profile FL1](#7-radio-profile-fl1)
8. [Timing](#8-timing)
9. [Tracker interaction](#9-tracker-interaction)
10. [MQTT bus](#10-mqtt-bus)
11. [Storage](#11-storage)
12. [HTTP and live synchronization](#12-http-and-live-synchronization)
13. [Test vectors](#13-test-vectors)
14. [Appendix A. Constants](#appendix-a-constants)

## 1. Conventions

- All multi-byte integers on the radio and the serial link are little-endian.
- Structures are written and read field by field, never by copying a packed structure, because padding and bit-field layout are compiler-defined ([0001](../docs/decisions/0001-protocol-definition.md)).
- Sizes are in bytes, times in milliseconds unless a name says otherwise, and coordinates in units of 1e-7 degree (`lat_e7`, `lon_e7`).
- `fix_time` is GNSS UTC in whole seconds since the Unix epoch.
- A random value is a 32-bit unsigned word from the hardware RNG (`esp_random()` on the boards, `secrets` or a seeded generator on the Pi), mapped onto an integer range `low..high` as `low + word * (high - low + 1) / 2^32`, rounded down.
- MQTT payloads and the database keep the wire encodings (`lat_e7`, `battery_mv`, the raw `flags` byte), so nothing is rounded between ingest and storage.
- The HTTP and WebSocket API converts to display units (degrees, volts, metres per second, named flags).

## 2. Addressing and identity

| Address | Meaning |
| --- | --- |
| `0x00` | The command post (the Pi) |
| `0x01` to `0xFD` | Trackers |
| `0xFE` | Reserved |
| `0xFF` | Broadcast; reserved and never used for encrypted traffic, because there is no shared key |

- Each tracker has a 1-byte device ID, the team's `net_id`, a 16-bit `key_ver`, and its own AES-128 key, all in the read-only `fl_keys` NVS partition, so every tracker runs the same firmware image ([0007](../docs/decisions/0007-key-provisioning.md)).
- A tracker without valid provisioning data shows "Not provisioned" and never transmits.
- A message for several trackers is sent as one copy per recipient.

## 3. Packet layout

### 3.1 Header

| Offset | Size | Field | Covered by GCM | Meaning |
| --- | --- | --- | --- | --- |
| 0 | 1 | `ver_type` | AAD | High 3 bits: protocol version, `1`. Low 5 bits: message type. |
| 1 | 1 | `net_id` | AAD | Team network ID. |
| 2 | 1 | `src` | AAD | End-to-end origin. |
| 3 | 1 | `dst` | AAD | End-to-end destination. |
| 4 | 4 | `counter` | AAD | Per-origin transmission counter, new for every attempt including retries. |
| 8 | 1 | `hop` | No | Bits 0-1: `hop_count`. Bits 2-3: `hop_limit` (`2`). Bits 4-7: reserved, zero. |
| 9 | 1 | `last_hop` | No | ID of the node that transmitted this copy. |

The encrypted body follows the header, then the 16-byte GCM tag.
A packet is `10 + body + 16` bytes.

### 3.2 Message types

| Type | Name | Direction | Body size | Total size | FL1 airtime |
| --- | --- | --- | --- | --- | --- |
| `0x01` | `STATUS` | Tracker to CP | 19 | 45 | 77 ms |
| `0x02` | `SOS` | Tracker to CP | 16 | 42 | 72 ms |
| `0x03` | `MAN_DOWN` | Tracker to CP | 16 | 42 | 72 ms |
| `0x04` | `EVENT_ACK` | CP to tracker | 3 | 29 | 57 ms |
| `0x05` | `COMMAND` | CP to tracker | 4 + text (0 to 48) | 30 to 78 | 57 to 113 ms |
| `0x06` | `COMMAND_ACK` | Tracker to CP | 3 | 29 | 57 ms |

Uplink types are `STATUS`, `SOS`, `MAN_DOWN`, and `COMMAND_ACK`; downlink types are `EVENT_ACK` and `COMMAND`.
Relay metadata is not a message type: it is the `hop` and `last_hop` header fields, so a relayed copy is byte-identical to the original apart from those two bytes.

### 3.3 Bodies

`STATUS` (19 bytes):

| Field | Type | Encoding |
| --- | --- | --- |
| `fix_time` | u32 | Time of the position sample, `0` when there is no fix |
| `lat_e7` | i32 | Latitude, -900000000 to 900000000 |
| `lon_e7` | i32 | Longitude, -1800000000 to 1800000000 |
| `speed_cms` | u16 | Ground speed in cm/s |
| `hdop_x10` | u8 | HDOP times 10, `0xFF` unknown |
| `sats` | u8 | Satellites used |
| `battery_mv` | u16 | Supply voltage in mV, `0` unavailable |
| `flags` | u8 | Status flags |

Status flags:

| Bit | Name | Meaning |
| --- | --- | --- |
| 0 | `FIX_VALID` | The GNSS reports a valid fix and a valid date and time |
| 1 | `MOVING` | Motion mode; also tells the Pi which cadence to expect |
| 2 | `SOS_ACTIVE` | An SOS is active until the wearer clears it |
| 3 | `MAN_DOWN_COUNTDOWN` | The man-down countdown is running |
| 4 | `MAN_DOWN_ACTIVE` | A man-down alarm is latched until the wearer clears it |
| 5 | `LOW_BATTERY` | The battery is low |
| 6 | `RELAY_ENABLED` | This tracker rebroadcasts other trackers' packets |
| 7 | `IMU_FAULT` | The MPU-6050 is not responding, so man-down detection is inactive |

In `STATUS`, `FIX_VALID` is set exactly when `fix_time` is not `0`.

`SOS` and `MAN_DOWN` (16 bytes each):

| Field | Type | Encoding |
| --- | --- | --- |
| `event_id` | u16 | Logical event ID, stable across retries, `1` to `65535` |
| `attempt` | u8 | `1` for the first transmission, incremented per retry, saturating at `255` |
| `fix_time` | u32 | Last valid fix time, `0` if never fixed |
| `lat_e7` | i32 | Last valid latitude |
| `lon_e7` | i32 | Last valid longitude |
| `flags` | u8 | Same bits as `STATUS` |

These messages carry the last valid fix, which can be older than a fix that has since been lost, so here `FIX_VALID` (the current GNSS state) only implies that `fix_time` is not `0`.

`EVENT_ACK` (3 bytes): `event_id` u16, `event_type` u8 (`0x02` or `0x03`).

`COMMAND` (4 + n bytes): `cmd_id` u16, `attempt` u8, `text_len` u8, then `text_len` bytes of text.
The Pi only sends 1 to 48 bytes of printable ASCII (`0x20` to `0x7E`); a tracker shows `?` in place of any byte outside that range.
`text_len` `0` is valid on the wire and is the 30-byte minimum.

`COMMAND_ACK` (3 bytes): `cmd_id` u16, `result` u8 (`0` accepted now, `1` duplicate of an already accepted command).

`event_id`, `cmd_id`, and `attempt` start at `1`; `0` is invalid.

### 3.4 Receive order and reject reasons

Receivers process a packet in this order, and state changes only after authentication ([0009](../docs/decisions/0009-replay-window.md)):

1. Check structure: at least header plus tag, version `1`, a known type, hop bits valid, `net_id` matches, and the length fits the type.
2. Check sender and direction: on the Pi, `src` must be an enabled tracker in the keystore, `dst` must be `0x00`, and the type must be an uplink type; on a tracker, `src` must be `0x00`, `dst` its own ID, and the type a downlink type.
3. Pre-check the replay window without changing it, and drop duplicates and stale counters.
4. Decrypt and verify the tag with the direction implied by the type.
5. Mark the counter in the window and persist the window.
6. Validate body fields.
7. Apply the logical-ID rules, then publish with the receive timestamp.

| Reason | Step | Meaning |
| --- | --- | --- |
| `truncated` | 1 | Shorter than header plus tag, or than the body of its type |
| `trailing_bytes` | 1 | Longer than the body of its type |
| `unsupported_version` | 1 | Version is not `1` |
| `unknown_type` | 1 | Type code is not defined |
| `reserved_bits` | 1 | `hop` bits 4 to 7 are not zero |
| `hop_fields` | 1 | `hop_count` above `hop_limit`, or `hop_limit` above `2` |
| `wrong_network` | 1 | `net_id` is another network's |
| `sender_or_direction` | 2 | Unknown or disabled sender, or addressing that does not match the type |
| `duplicate` | 3 | The counter was already accepted (another copy of the same transmission) |
| `stale` | 3 | The counter is `0` or below the window |
| `auth_failed` | 4 | Wrong key, wrong direction, or anything protected was changed |
| `body_invalid` | 6 | A field is out of range: `FIX_VALID` inconsistent with `fix_time`, coordinates out of range, an ID or attempt of `0`, `text_len` not matching the text, an undefined `event_type` or `result` |

Rejections are counted and logged by reason and never raise out of the receive path.

## 4. Security

### 4.1 Keys

- Each tracker has its own random AES-128 key, shared only with the Pi; the same key protects both directions and the nonce separates them.
- Keys are generated on the Pi with the operating system's random generator and delivered in the tracker's read-only `fl_keys` NVS partition ([provisioning procedure](../deploy/provisioning/README.md)).
- Each provisioning run increments the device's `key_ver`; counters, replay windows, and logical IDs restart with a new `key_ver`.
- Flash and NVS encryption stay off on every board until the Phase 12 field build ([0007](../docs/decisions/0007-key-provisioning.md)).

### 4.2 Nonce and AAD

The 12-byte GCM nonce is rebuilt by the receiver and never sent:

| Bytes | Content |
| --- | --- |
| 0 | Direction: `0x01` uplink (tracker to Pi), `0x02` downlink (Pi to tracker) |
| 1 | `net_id` |
| 2 | `src` |
| 3 | `dst` |
| 4 to 7 | Zero |
| 8 to 11 | `counter`, little-endian |

The additional authenticated data is the first 8 header bytes (`ver_type`, `net_id`, `src`, `dst`, `counter`).

### 4.3 Counters

- Each tracker keeps one 32-bit uplink counter for every packet it originates, and the Pi keeps one 32-bit downlink counter per tracker.
- Counters start at `1`, increase by one per transmission, and never wrap; a counter at `0xFFFFFFFF` stops the sender until it gets a new key.
- A tracker reserves counters in blocks of 256: it stores the first unreserved value (the mark) in NVS, commits it, and only then uses the block.
- When fewer than 64 reserved values remain, the next block is reserved in the background, off the transmit path.
- After a restart the tracker resumes from the stored mark, skipping the unused rest of the old block, so no value is used twice.
- If the stored `key_ver` differs from the provisioned one, the mark is reset to `1` before the new `key_ver` is stored.
- The Pi increments the downlink counter in SQLite and commits it in the transaction that records the send attempt, before the packet reaches the gateway.

### 4.4 Replay window

- Each receiver keeps, per device and direction, the highest accepted counter and a 64-bit bitmap of the 64 counters at and below it (RFC 4303 style).
- A counter is new if it is above the highest, or inside the window and not yet marked; it is a duplicate if inside the window and marked; it is stale if it is `0` or 64 or more below the highest.
- A forward jump of 64 or more clears the bitmap.
- The window is persisted with every accepted packet on the Pi and with every accepted downlink on a tracker, and is reset when `key_ver` changes.
- Only packets that pass step 5 refresh last-seen and communications-loss timing.

### 4.5 Relay metadata

- `ver_type`, `net_id`, `src`, `dst`, `counter`, and the body are authenticated end to end and never change in flight.
- `hop_count` and `last_hop` are unauthenticated: relays increment `hop_count` and write their own ID into `last_hop`.
- The Pi records `hop_count` and `last_hop` as untrusted path diagnostics and never uses them for state, alerts, or acknowledgments.

### 4.6 Logical message IDs

- Each tracker allocates `event_id` for `SOS` and `MAN_DOWN` from one sequence per `key_ver`, from `1` to `65535`, wrapping to `1` (never `0`).
- IDs are reserved in blocks of 16 in NVS and refilled in the background when fewer than 4 remain; taking an ID never waits for flash, and a failed write never delays an event.
- Every retry repeats `event_id` with a new `counter`.
- The Pi records an event once per `(dev_id, key_ver, event_id)`; a copy is a retry if the previous copy of that event arrived less than 600,000 ms earlier, and otherwise a new event.
- The Pi answers every authenticated copy, new or retry, with an `EVENT_ACK` echoing `event_id` and the copy's type; a tracker stops retrying only on an authenticated `EVENT_ACK` matching both `event_id` and `event_type` of its active event.
- The outbox allocates `cmd_id` per recipient and `key_ver`, starting at `1`, one per command; every attempt repeats it, and the outbox warns when fewer than 1,024 IDs remain.
- A tracker keeps a 64-entry window over accepted `cmd_id` values: a new one is shown and acknowledged with result `0`; a repeat or an ID below the window is acknowledged with result `1` and not shown again.
- The outbox marks a delivery acknowledged only for an authenticated `COMMAND_ACK` from the addressed tracker with the matching `cmd_id`.
- After command attempt 8, the outbox allows a final 30,000 ms reply window with ±20% jitter before marking the delivery unconfirmed.
  Pending deadlines and consumed attempts survive restart; [0043](../docs/decisions/0043-outbox-recovery.md) defines crash recovery and late acknowledgments.

### 4.7 Sample ordering

The Pi applies these rules to every authenticated, fresh `STATUS`, `SOS`, and `MAN_DOWN` ([0012](../docs/decisions/0012-sample-ordering.md)):

| Case | Marker | Trail | Geofences | Last-seen |
| --- | --- | --- | --- | --- |
| `fix_time` is `0` (no sample) | Unchanged | Unchanged | Not evaluated | Refreshed |
| `fix_time` newer than the marker | Moves | Point added | Evaluated | Refreshed |
| `fix_time` equal to an existing sample | Unchanged | Unchanged | Not evaluated | Refreshed |
| `fix_time` older than the marker | Unchanged | Point inserted at its time | Not evaluated | Refreshed |

- Battery, flags, and motion mode are applied only when `(key_ver, counter)` is newer than the last applied pair ([0015](../docs/decisions/0015-sqlite-schema.md)).
- An `SOS` or `MAN_DOWN` alert clears only when a `STATUS` without `SOS_ACTIVE` (or `MAN_DOWN_ACTIVE`) arrives whose `(key_ver, counter)` is newer than the newest copy of that event.
- The Pi's clock is never compared with `fix_time`.

## 5. Relay rules

A tracker with relaying enabled checks every packet it hears that is not addressed to it, using the header only, in this order:

1. The header passes step 1 of [section 3.4](#34-receive-order-and-reject-reasons) for its own network.
2. `src` and `dst` are not this tracker, and `dst` is not `0xFF`.
3. `hop_count` is below `hop_limit`, and `hop_limit` is at most `2`.
4. `(src, counter)` is not in the seen cache, which holds 32 entries for 30,000 ms each and evicts the oldest when full; the entry is inserted by this check.
5. The `(src, dst)` token bucket has a token: it holds 6 tokens and refills at one per second.

An eligible packet is rebroadcast once after a random 100 to 400 ms wait and channel activity detection, with `hop_count` plus one and `last_hop` set to the relay's ID.
Relays never decrypt or re-encrypt.

## 6. Serial framing

### 6.1 Frame format

```text
COBS( frame_type:u8 | seq:u8 | payload:0..255 | crc16:u16 LE ) 0x00
```

- `0x00` ends every frame, and COBS guarantees it never appears inside one.
- COBS is the canonical form: a final run of 254 non-zero bytes gets no extra `0x01` code byte.
- The CRC is CRC-16/CCITT-FALSE (polynomial `0x1021`, initial value `0xFFFF`, no reflection, no final XOR) over `frame_type`, `seq`, and `payload`; its check value for `123456789` is `0x29B1`.
- `seq` is a per-direction counter that wraps at 256 and lets each side log dropped frames.
- The largest encoded frame is 262 bytes including the delimiter.
- A receiver discards any frame longer than 261 bytes before its delimiter (counted as an overflow), any frame that is not valid COBS, any frame shorter than 4 decoded bytes, any CRC mismatch, and any undefined frame type, and resynchronizes at the next `0x00` without losing the frame that follows.

### 6.2 Frame types and payloads

| Type | Name | Direction | Payload |
| --- | --- | --- | --- |
| `0x01` | `RADIO_RX` | Gateway to Pi | `rssi_dbm_x10` i16, `snr_db_x4` i8, `freq_err_hz` i32, `gw_uptime_ms` u32, then the raw LoRa packet |
| `0x02` | `RADIO_TX` | Pi to gateway | `tx_ref` u16, then the raw LoRa packet |
| `0x03` | `TX_RESULT` | Gateway to Pi | `tx_ref` u16, `status` u8, `airtime_ms` u16 (5 bytes) |
| `0x04` | `HELLO` | Gateway to Pi | `boot_id` u32, `fw_major` u8, `fw_minor` u8, `fw_patch` u8, `radio_profile_id` u8 (8 bytes) |
| `0x05` | `HEARTBEAT` | Gateway to Pi | `rx_ok` u32, `rx_crc_errors` u32, `tx_ok` u32, `tx_failed` u32, `serial_errors` u32, `queue_depth` u8 (21 bytes) |
| `0x06` | `LOG` | Gateway to Pi | UTF-8 text; invalid sequences are replaced on decode |
| `0x07` | `HELLO_REQ` | Pi to gateway | Empty |

`TX_RESULT` status: `0` OK, `1` channel busy, `2` queue full, `3` too long, `4` radio error.
`radio_profile_id` `1` is [FL1](#7-radio-profile-fl1).

### 6.3 Gateway behavior

- The gateway is a transparent radio modem: it never decrypts, interprets, or changes packets, and holds no keys.
- All gateway diagnostics go out as `LOG` frames through an `esp_log_set_vprintf` hook, so nothing writes raw text into the binary stream.
- Ingest ignores bytes until the first valid frame after a `HELLO`, because ROM and bootloader output before `app_main` cannot be hooked.
- `HELLO` is sent at boot and in answer to `HELLO_REQ`; a new `boot_id` tells ingest the gateway restarted, so it resends pending downlinks.
- `HEARTBEAT` is sent every 5,000 ms.
- The gateway queues at most 8 `RADIO_TX` frames and answers every one with a `TX_RESULT`.
- Before each transmission it runs channel activity detection, retrying up to 3 times after a random 50 to 150 ms wait; if the channel stays busy it reports `channel busy`.
- LoRa packets that fail the PHY CRC are counted in `HEARTBEAT` and not forwarded.
- The Pi stamps the receive time on arrival; `gw_uptime_ms` only measures gateway-side latency.
- The link runs at 115200 baud.

## 7. Radio profile FL1

| Setting | Value |
| --- | --- |
| Frequency | 915.0 MHz, single channel |
| Bandwidth | 500 kHz |
| Spreading factor | 9 |
| Coding rate | 4/5 |
| Preamble | 8 symbols |
| Sync word | `0x12` (private) |
| Header and CRC | Explicit header, PHY CRC on, low data rate optimization off |
| TX power | 20 dBm at the antenna port on every board; the SX1262 setting is lower by the front end's gain, measured in Phase 2 |
| Receiver mode | Continuous receive between transmissions |

- Time on air follows the Semtech SX126x formula; the longest packet (78 bytes) takes 113 ms, under the 400 ms dwell limit recorded in [0004](../docs/decisions/0004-lora-settings.md).
- Three trackers at the moving cadence plus one relay occupy 3.85% of airtime, inside the 10% channel-load budget.
- `uv run python -m fireteam_link.protocol.airtime` in `commandpost/` prints the full table.

## 8. Timing

| Traffic | Initial send | Retry schedule | Jitter | Stop condition |
| --- | --- | --- | --- | --- |
| `STATUS`, moving | Every 10,000 ms | None | ±10% | Never stops |
| `STATUS`, still | Every 60,000 ms | None | ±10% | Never stops |
| `STATUS`, state change | When still turns to moving, and when SOS or man-down state changes | None | 0 to 500 ms | Not applicable |
| `SOS`, `MAN_DOWN` | Immediately, after channel activity detection | Waits of 2,000, 4,000, 8,000, then 15,000 ms repeating | ±25% of each wait | Matching `EVENT_ACK` |
| `COMMAND` | When submitted; recipients 300 ms apart | Waits of 3,000, 6,000, 12,000, 24,000, then 30,000 ms, at most 8 attempts | ±20% of each wait | Matching `COMMAND_ACK`, or the delivery becomes unconfirmed |
| `EVENT_ACK`, `COMMAND_ACK` | Once per received copy, including duplicates | None | 0 to 200 ms | Not applicable |
| Relay rebroadcast | After a random wait, then channel activity detection | None | 100 to 400 ms | Seen-cache hit or hop limit |

- Every transmitter runs channel activity detection before sending, with up to 3 retries after a random 50 to 150 ms wait; a tracker whose channel stays busy skips that attempt and keeps its schedule.
- A pending SOS or man-down attempt is dropped if its matching `EVENT_ACK` arrives while it waits for the channel.
- The communications-loss threshold is `3 × interval × 1.1 + 2,000 ms` for the cadence implied by the last `MOVING` flag: 35,000 ms moving and 200,000 ms still.
- Deadlines on the boards use `esp_timer_get_time()`, and intervals on the Pi use the monotonic clock.

## 9. Tracker interaction

### 9.1 Inputs

| Input | Hardware | Action | Effect |
| --- | --- | --- | --- |
| SOS | External guarded button | Hold 1,500 ms | Sends `SOS` and confirms with a long buzzer tone |
| Cancel / acknowledge | Onboard user button | Short press during the countdown | Cancels the countdown and resumes monitoring |
| Cancel / acknowledge | Onboard user button | Short press otherwise | Shows the most recent received message |
| Cancel / acknowledge | Onboard user button | Hold 3,000 ms while man-down or SOS is active | Clears the active alarm; if both are active, both clear |

- Buttons use the internal pull-up and a falling-edge interrupt that only sets a flag; the input task polls every 10 ms, re-reads the level after a 20 ms debounce, reports a hold as soon as its threshold is reached, and waits for release plus 20 ms.
- A short press of the SOS button does nothing.
- The IMU is read every 20 ms; 25 consecutive failed reads, or the same span of elapsed time, set `IMU_FAULT`.

### 9.2 Message presentation

- A new `COMMAND` is acknowledged at once with `COMMAND_ACK` result `0`, because acknowledgment means acceptance, not reading.
- The buzzer plays two short chirps, the display wakes and shows the text for 30,000 ms, and the tracker keeps the last 5 messages in RAM.
- Display priority, highest first: man-down countdown, man-down or SOS active, new message, idle status.
- A message that arrives during a countdown is queued and shown after it ends.

### 9.3 State transition table

The tracker runs two state machines.
The SOS machine starts in `SOS_IDLE` and the man-down machine starts in `MONITORING`.
Every row is a firmware test case in Phase 3.

| Row | Machine | From | Event | Guard | To | Actions |
| --- | --- | --- | --- | --- | --- | --- |
| S1 | SOS | `SOS_IDLE` | SOS button held 1,500 ms | None | `SOS_ACTIVE` | Take an `event_id`; send `SOS` attempt 1; long buzzer tone; set `SOS_ACTIVE`; send `STATUS` |
| S2 | SOS | `SOS_IDLE` | SOS button released before 1,500 ms | None | `SOS_IDLE` | None |
| S3 | SOS | `SOS_ACTIVE` | Retry wait expired | No matching `EVENT_ACK` yet | `SOS_ACTIVE` | Send the next attempt with a new counter; start the next wait |
| S4 | SOS | `SOS_ACTIVE` | Matching `EVENT_ACK` | `event_id` and `event_type` match | `SOS_ACTIVE` | Stop retries; the flag stays set |
| S5 | SOS | `SOS_ACTIVE` | SOS button held 1,500 ms | None | `SOS_ACTIVE` | None; the active event continues |
| S6 | SOS | `SOS_ACTIVE` | User button held 3,000 ms | None | `SOS_IDLE` | Clear `SOS_ACTIVE`; stop retries; send `STATUS` immediately |
| M1 | Man-down | `MONITORING` | Peak acceleration of at least 2.5 g | `IMU_FAULT` not set | `IMPACT_SEEN` | Keep the 1,000 ms mean gravity vector before the impact |
| M2 | Man-down | `MONITORING` | 25 failed IMU reads | None | `MONITORING` | Set `IMU_FAULT`; detection paused until reads succeed |
| M3 | Man-down | `IMPACT_SEEN` | Orientation change of at least 60 degrees | Within 2,000 ms of the impact | `STILLNESS_CHECK` | None |
| M4 | Man-down | `IMPACT_SEEN` | 2,000 ms without that orientation change | None | `MONITORING` | None |
| M5 | Man-down | `IMPACT_SEEN` | 25 failed IMU reads | None | `MONITORING` | Set `IMU_FAULT` |
| M6 | Man-down | `STILLNESS_CHECK` | Movement detected | Acceleration deviation of at least 0.05 g or rotation of at least 10 degrees per second | `MONITORING` | None |
| M7 | Man-down | `STILLNESS_CHECK` | 30,000 ms of stillness | None | `COUNTDOWN` | Continuous buzzer; show the countdown; set `MAN_DOWN_COUNTDOWN`; send `STATUS` |
| M8 | Man-down | `STILLNESS_CHECK` | 25 failed IMU reads | None | `MONITORING` | Set `IMU_FAULT` |
| M9 | Man-down | `COUNTDOWN` | User button short press | None | `MONITORING` | Stop the buzzer; clear `MAN_DOWN_COUNTDOWN`; send `STATUS` |
| M10 | Man-down | `COUNTDOWN` | SOS button held 1,500 ms | None | `MONITORING` | Stop the buzzer; clear `MAN_DOWN_COUNTDOWN`; the SOS machine runs S1 |
| M11 | Man-down | `COUNTDOWN` | 15,000 ms expired | None | `ALARM_ACTIVE` | Take an `event_id`; send `MAN_DOWN` attempt 1; clear `MAN_DOWN_COUNTDOWN`; set `MAN_DOWN_ACTIVE` |
| M12 | Man-down | `ALARM_ACTIVE` | Retry wait expired | No matching `EVENT_ACK` yet | `ALARM_ACTIVE` | Send the next attempt with a new counter; start the next wait |
| M13 | Man-down | `ALARM_ACTIVE` | Matching `EVENT_ACK` | `event_id` and `event_type` match | `ALARM_ACTIVE` | Stop retries; the alarm stays latched |
| M14 | Man-down | `ALARM_ACTIVE` | Movement detected | None | `ALARM_ACTIVE` | None; movement never clears the alarm, because a casualty may be carried |
| M15 | Man-down | `ALARM_ACTIVE` | User button held 3,000 ms | None | `COOL_DOWN` | Clear `MAN_DOWN_ACTIVE`; stop retries; send `STATUS` immediately; if SOS is active, the SOS machine runs S6 |
| M16 | Man-down | `COOL_DOWN` | Peak acceleration of at least 2.5 g | None | `COOL_DOWN` | None; getting up does not re-trigger |
| M17 | Man-down | `COOL_DOWN` | 10,000 ms expired | None | `MONITORING` | None |
| M18 | Man-down | `MONITORING` | IMU reads succeed again | `IMU_FAULT` set | `MONITORING` | Clear `IMU_FAULT`; detection resumes |

- While `IMU_FAULT` is set, the man-down machine stays in `MONITORING` and cannot trigger, and the Pi sees the flag in every `STATUS`.
- A countdown or a latched alarm that is already running continues through an IMU fault, so a real fall is not cancelled by a failing sensor.
- A user-button hold with no active alarm and a user-button short press outside the countdown only affect the display ([section 9.2](#92-message-presentation)).

### 9.4 Man-down detector

Provisional values, tuned in Phase 11 ([0006](../docs/decisions/0006-tracker-interaction.md)):

| Parameter | Starting value |
| --- | --- |
| Sample rate | 50 Hz |
| Impact | Peak acceleration magnitude of at least 2.5 g |
| Orientation change | At least 60 degrees between the 1,000 ms mean gravity vector before the impact and the 2,000 ms mean after |
| Stillness | Standard deviation of the acceleration magnitude below 0.05 g and rotation below 10 degrees per second, for 30,000 ms |
| Motion mode moving | GNSS speed above 0.7 m/s, or acceleration deviation above 0.08 g over 5,000 ms |
| Motion mode still | Both conditions false for 20,000 ms |

## 10. MQTT bus

Mosquitto 2 listens only on `127.0.0.1:1883`, with a user and password per service and an ACL per user ([0014](../docs/decisions/0014-mqtt-bus.md), [`deploy/mosquitto/`](../deploy/mosquitto/README.md)).
All services use MQTT v5, a fixed client ID, `clean_start = False`, and a session expiry of 3,600 s.
`{dev}` is the tracker's decimal device ID.

| Topic | Publisher | Subscribers | QoS | Retained | Expiry | Payload schema |
| --- | --- | --- | --- | --- | --- | --- |
| `fl/v1/up/status/{dev}` | ingest | state | 1 | No | None | `fl.up.status/1` |
| `fl/v1/up/urgent/{dev}` | ingest | state | 1 | No | None | `fl.up.urgent/1` |
| `fl/v1/up/command-ack/{dev}` | ingest | outbox | 1 | No | None | `fl.up.command-ack/1` |
| `fl/v1/down/event-ack/{dev}` | state | ingest | 1 | No | 10 s | `fl.down.event-ack/1` |
| `fl/v1/down/command/{dev}` | outbox | ingest | 1 | No | 10 s | `fl.down.command/1` |
| `fl/v1/down/result/{dev}` | ingest | outbox | 1 | No | None | `fl.down.result/1` |
| `fl/v1/rpc/outbox/submit` | api | outbox | 1 | No | 5 s | `fl.rpc.outbox.submit/1` |
| `fl/v1/rpc/reply/api` | outbox | api | 1 | No | 5 s | `fl.rpc.reply.api/1` |
| `fl/v1/notify/geofences` | api | state | 1 | No | None | `fl.notify.geofences/1` |
| `fl/v1/notify/commit` | every writer | api | 0 | No | None | `fl.notify.commit/1` |
| `fl/v1/svc/{service}/online` | each service | api | 1 | Yes | None | `fl.svc.online/1` |

- Payloads are compact JSON with a `schema` field naming their JSON Schema in [`protocol/mqtt/`](mqtt/topics.json); [`topics.json`](mqtt/topics.json) is the machine-readable copy of this table.
- QoS 1 can deliver twice, so every consumer is idempotent: transmissions carry `msg_key = "{dev}:{key_ver}:{counter}"`, urgent events deduplicate by logical ID, positions by `fix_time`, and acknowledgments by `cmd_id`.
- Only service presence is retained: each service publishes `"online": true` and leaves a retained last will with `"online": false`; SQLite is the only source of truth.
- Ingest sends a downlink only when the request matches a committed record: the urgent event exists, or the delivery is `pending` or `sent`.
- `fl/v1/down/result/{dev}` reports the outcome of `COMMAND` attempts only.
  For an `EVENT_ACK`, ingest logs the `TX_RESULT` and publishes nothing: no service tracks acknowledgment deliveries, because a tracker that misses one retries the event and every retry is answered with a new `EVENT_ACK` ([section 4.6](#46-logical-message-ids)).

## 11. Storage

The reference schema is [`protocol/storage/schema.sql`](storage/schema.sql) ([0015](../docs/decisions/0015-sqlite-schema.md)).

- One SQLite database in WAL mode with `synchronous = FULL`, `foreign_keys = ON`, and `busy_timeout = 5000`; `FULL` keeps a used downlink counter durable across a power cut.
- Every table is `STRICT`, times are integer milliseconds with a `_ms` suffix, `fix_time` stays in seconds, and coordinates stay in `lat_e7` and `lon_e7`.
- Each table has exactly one owning service, the only one allowed to write it, enforced by an SQLite authorizer ([0013](../docs/decisions/0013-service-architecture.md)).
- Every write the dashboard must see appends a row to `changes` in the same transaction, carrying a global `seq` and the entity's full new state.
- `PRAGMA user_version` numbers the schema; only the one-shot `migrate` unit changes it.

## 12. HTTP and live synchronization

The HTTP contract is [`protocol/api/openapi.yaml`](api/openapi.yaml), the WebSocket messages are [`protocol/api/live.schema.json`](api/live.schema.json), and the client rules are worked through in [`protocol/api/sync-cases.md`](api/sync-cases.md) ([0016](../docs/decisions/0016-http-and-live-sync.md)).

- All routes are under `/api/v1`, exchange JSON, and report errors as RFC 9457 problem details; every route except `POST /session` and `GET /health` needs the operator session ([0018](../docs/decisions/0018-operator-access.md)).
- `GET /snapshot` reads everything in one transaction and carries the `seq` of the newest change it includes.
- The client loads the snapshot, opens `/live`, and sends `{"type": "subscribe", "after_seq": n}`; the server replays every change after `n`, then streams new ones.
- The client applies a change only if its `seq` is one more than the last applied; it ignores older or equal ones and resynchronizes on a gap.
- A `change` with `op` `upsert` carries the entity's full state in the same shape as in the snapshot (the OpenAPI component named by `x-fl-data-schemas` in `live.schema.json`); a `delete` carries the entity's key fields.
- The server sends a heartbeat every 10,000 ms; the client resynchronizes if two heartbeats in a row are ahead of its `seq`, and reconnects after 25,000 ms of silence with a backoff from 500 ms to 5,000 ms.
- The server sends `resync` and closes when a client falls 500 changes behind or asks for a `seq` older than the retained change log.
- Close code `4401` means no session and `4409` means a newer connection replaced this one.
- Message text is 1 to 48 characters of printable ASCII; the API rejects anything else with 422.

## 13. Test vectors

The vectors in [`test-vectors/`](test-vectors/) are generated by `uv run python -m fireteam_link.protocol.vectors` in `commandpost/`, and CI fails if regenerating them changes any byte.
The keys in them are test-only keys derived from a public label.

| File | Contents | Decisions |
| --- | --- | --- |
| [`packets.json`](test-vectors/packets.json) | Every message type at minimum, maximum, and typical values; negative packets with their reject reasons; relay metadata changes; every pair of distinct keys | 0002, 0007, 0008, 0010 |
| [`nonces.json`](test-vectors/nonces.json) | Nonce construction for both directions and counter edges | 0008 |
| [`frames.json`](test-vectors/frames.json) | Every frame type and payload length class; byte streams with corruption, garbage, oversize frames, and split reads | 0003 |
| [`replay.json`](test-vectors/replay.json) | Counter sequences with new, duplicate, and stale results | 0009 |
| [`relay.json`](test-vectors/relay.json) | Relay eligibility for every rule, the seen cache, and the rate limit | 0005, 0010 |
| [`ids.json`](test-vectors/ids.json) | Event ID blocks across restarts and wrap, the recency rule, the command window, and `cmd_id` allocation | 0011 |
| [`ordering.json`](test-vectors/ordering.json) | Late, equal, older, and missing samples, field ordering, and alert clearing | 0012, 0015 |

The MQTT payload examples in [`mqtt/examples/`](mqtt/topics.json) and the synchronization cases in [`api/sync-cases.json`](api/sync-cases.json) complete the contract on the Pi side.

## Appendix A. Constants

Every name is the dotted path of the value in [`constants.json`](constants.json).
Values are JSON literals.

<!-- constants-table:start -->
| Name | Value | Meaning |
| --- | --- | --- |
| `format_version` | `1` | Version of the constants file format |
| `packet.protocol_version` | `1` | Protocol version in the high 3 bits of ver_type |
| `packet.header_len` | `10` | Header bytes |
| `packet.aad_len` | `8` | Header bytes covered as AAD |
| `packet.tag_len` | `16` | GCM tag bytes |
| `packet.nonce_len` | `12` | GCM nonce bytes |
| `packet.key_len` | `16` | AES key bytes (AES-128) |
| `packet.max_command_text` | `48` | Longest COMMAND text |
| `packet.max_packet_len` | `78` | Longest packet (a COMMAND with 48 characters) |
| `packet.addr_command_post` | `0` | Address of the command post |
| `packet.addr_broadcast` | `255` | Broadcast address, never used for encrypted traffic |
| `packet.tracker_id_min` | `1` | Lowest tracker ID |
| `packet.tracker_id_max` | `253` | Highest tracker ID |
| `packet.hop_limit` | `2` | Hop limit set by originators and the highest accepted |
| `packet.command_text_min_byte` | `32` | Lowest byte allowed in COMMAND text |
| `packet.command_text_max_byte` | `126` | Highest byte allowed in COMMAND text |
| `message_types.STATUS` | `1` | Type code of STATUS |
| `message_types.SOS` | `2` | Type code of SOS |
| `message_types.MAN_DOWN` | `3` | Type code of MAN_DOWN |
| `message_types.EVENT_ACK` | `4` | Type code of EVENT_ACK |
| `message_types.COMMAND` | `5` | Type code of COMMAND |
| `message_types.COMMAND_ACK` | `6` | Type code of COMMAND_ACK |
| `body_len.STATUS` | `19` | STATUS body bytes |
| `body_len.SOS` | `16` | SOS body bytes |
| `body_len.MAN_DOWN` | `16` | MAN_DOWN body bytes |
| `body_len.EVENT_ACK` | `3` | EVENT_ACK body bytes |
| `body_len.COMMAND_MIN` | `4` | COMMAND body without text |
| `body_len.COMMAND_MAX` | `52` | COMMAND body with 48 characters |
| `body_len.COMMAND_ACK` | `3` | COMMAND_ACK body bytes |
| `status_flags.FIX_VALID` | `0` | Bit position of FIX_VALID |
| `status_flags.MOVING` | `1` | Bit position of MOVING |
| `status_flags.SOS_ACTIVE` | `2` | Bit position of SOS_ACTIVE |
| `status_flags.MAN_DOWN_COUNTDOWN` | `3` | Bit position of MAN_DOWN_COUNTDOWN |
| `status_flags.MAN_DOWN_ACTIVE` | `4` | Bit position of MAN_DOWN_ACTIVE |
| `status_flags.LOW_BATTERY` | `5` | Bit position of LOW_BATTERY |
| `status_flags.RELAY_ENABLED` | `6` | Bit position of RELAY_ENABLED |
| `status_flags.IMU_FAULT` | `7` | Bit position of IMU_FAULT |
| `command_ack_results.ACCEPTED` | `0` | COMMAND_ACK: accepted and shown now |
| `command_ack_results.DUPLICATE` | `1` | COMMAND_ACK: already accepted, not shown again |
| `directions.UPLINK` | `1` | Nonce direction byte, tracker to Pi |
| `directions.DOWNLINK` | `2` | Nonce direction byte, Pi to tracker |
| `framing.max_payload` | `255` | Largest frame payload |
| `framing.max_encoded` | `262` | Largest encoded frame including the delimiter |
| `framing.rx_buffer` | `512` | Receive buffer on both sides |
| `framing.crc_poly` | `4129` | CRC-16/CCITT-FALSE polynomial (0x1021) |
| `framing.crc_init` | `65535` | CRC initial value (0xFFFF) |
| `framing.baud` | `115200` | Serial baud rate |
| `framing.tx_queue_len` | `8` | Pending RADIO_TX frames the gateway queues |
| `framing.cad_retries` | `3` | Channel activity detection retries before giving up |
| `framing.cad_wait_min_ms` | `50` | Shortest wait between CAD retries |
| `framing.cad_wait_max_ms` | `150` | Longest wait between CAD retries |
| `framing.heartbeat_interval_ms` | `5000` | HEARTBEAT period |
| `frame_types.RADIO_RX` | `1` | Frame type code of RADIO_RX |
| `frame_types.RADIO_TX` | `2` | Frame type code of RADIO_TX |
| `frame_types.TX_RESULT` | `3` | Frame type code of TX_RESULT |
| `frame_types.HELLO` | `4` | Frame type code of HELLO |
| `frame_types.HEARTBEAT` | `5` | Frame type code of HEARTBEAT |
| `frame_types.LOG` | `6` | Frame type code of LOG |
| `frame_types.HELLO_REQ` | `7` | Frame type code of HELLO_REQ |
| `tx_status.OK` | `0` | TX_RESULT status OK |
| `tx_status.CHANNEL_BUSY` | `1` | TX_RESULT status CHANNEL_BUSY |
| `tx_status.QUEUE_FULL` | `2` | TX_RESULT status QUEUE_FULL |
| `tx_status.TOO_LONG` | `3` | TX_RESULT status TOO_LONG |
| `tx_status.RADIO_ERROR` | `4` | TX_RESULT status RADIO_ERROR |
| `radio.profile_name` | `"FL1"` | Radio profile name |
| `radio.profile_id` | `1` | Radio profile ID in HELLO |
| `radio.frequency_hz` | `915000000` | Center frequency |
| `radio.bandwidth_hz` | `500000` | LoRa bandwidth |
| `radio.spreading_factor` | `9` | LoRa spreading factor |
| `radio.coding_rate_denominator` | `5` | Coding rate 4/5 |
| `radio.preamble_symbols` | `8` | Preamble length |
| `radio.sync_word` | `18` | Private sync word (0x12) |
| `radio.explicit_header` | `true` | Explicit LoRa header |
| `radio.phy_crc` | `true` | LoRa PHY CRC |
| `radio.low_data_rate_optimize` | `false` | Low data rate optimization |
| `radio.tx_power_dbm_at_antenna` | `20` | Transmit power at the antenna port |
| `radio.dwell_limit_ms` | `400` | Regulatory dwell limit no packet may exceed |
| `radio.channel_load_budget_pct` | `10` | Channel occupancy budget at normal cadence |
| `timing.status_moving_ms` | `10000` | STATUS interval while moving |
| `timing.status_still_ms` | `60000` | STATUS interval while still |
| `timing.status_jitter_pct` | `10` | STATUS interval jitter, plus or minus |
| `timing.mode_change_jitter_max_ms` | `500` | Longest delay of a state-change STATUS |
| `timing.urgent_waits_ms` | `[2000, 4000, 8000, 15000]` | Waits between urgent attempts; the last repeats |
| `timing.urgent_jitter_pct` | `25` | Urgent wait jitter, plus or minus |
| `timing.command_waits_ms` | `[3000, 6000, 12000, 24000, 30000, 30000, 30000]` | Waits after command attempts 1 to 7 |
| `timing.command_max_attempts` | `8` | Command attempts before the delivery is unconfirmed |
| `timing.command_jitter_pct` | `20` | Command wait jitter, plus or minus |
| `timing.command_stagger_ms` | `300` | Gap between recipients of one message |
| `timing.ack_jitter_max_ms` | `200` | Longest delay before an acknowledgment |
| `timing.relay_delay_min_ms` | `100` | Shortest relay wait |
| `timing.relay_delay_max_ms` | `400` | Longest relay wait |
| `timing.seen_cache_ttl_ms` | `30000` | Seen-cache entry lifetime |
| `timing.seen_cache_entries` | `32` | Seen-cache capacity |
| `timing.comms_loss_intervals` | `3` | Missed intervals before communications loss |
| `timing.comms_loss_jitter_pct` | `110` | Interval scale for jitter (110 means 1.1) |
| `timing.comms_loss_margin_ms` | `2000` | Margin added to the communications-loss threshold |
| `inputs.sos_hold_ms` | `1500` | SOS button hold |
| `inputs.cancel_hold_ms` | `3000` | User button hold that clears an alarm |
| `inputs.button_poll_ms` | `10` | Input task poll period |
| `inputs.button_debounce_ms` | `20` | Debounce delay |
| `inputs.imu_period_ms` | `20` | IMU read period (50 Hz) |
| `inputs.imu_fault_after_reads` | `25` | Failed IMU reads before IMU_FAULT |
| `inputs.message_display_ms` | `30000` | Time a new message stays on screen |
| `inputs.message_history` | `5` | Messages kept in RAM |
| `man_down.impact_threshold_mg` | `2500` | Impact threshold (2.5 g) |
| `man_down.orientation_change_deg` | `60` | Orientation change after an impact |
| `man_down.orientation_window_ms` | `2000` | Window for the orientation change |
| `man_down.pre_impact_mean_ms` | `1000` | Mean gravity window before the impact |
| `man_down.stillness_ms` | `30000` | Stillness before the countdown |
| `man_down.stillness_accel_std_mg` | `50` | Stillness limit on acceleration deviation (0.05 g) |
| `man_down.stillness_gyro_dps` | `10` | Stillness limit on rotation |
| `man_down.countdown_ms` | `15000` | Countdown before the alarm |
| `man_down.cool_down_ms` | `10000` | Cool-down after clearing an alarm |
| `man_down.moving_speed_cms` | `70` | GNSS speed for moving mode (0.7 m/s) |
| `man_down.moving_accel_std_mg` | `80` | Acceleration deviation for moving mode (0.08 g) |
| `man_down.moving_window_ms` | `5000` | Window for the moving test |
| `man_down.still_hold_ms` | `20000` | Time both moving tests must be false before still mode |
| `security.counter_block` | `256` | Counter values reserved per NVS write |
| `security.counter_refill_remaining` | `64` | Remaining values that trigger the background refill |
| `security.replay_window` | `64` | Replay window size |
| `security.event_id_block` | `16` | Event IDs reserved per NVS write |
| `security.event_id_refill_remaining` | `4` | Remaining IDs that trigger the refill |
| `security.event_retry_horizon_ms` | `600000` | Recency rule for urgent retries (10 minutes) |
| `security.command_id_window` | `64` | Tracker window over accepted cmd_id values |
| `security.relay_bucket_tokens` | `6` | Relay token bucket size per (src, dst) |
| `security.relay_refill_per_s` | `1` | Relay tokens added per second |
| `pi.mqtt_topic_prefix` | `"fl/v1"` | Prefix of every MQTT topic |
| `pi.mqtt_host` | `"127.0.0.1"` | Broker listen address |
| `pi.mqtt_port` | `1883` | Broker port |
| `pi.mqtt_qos` | `1` | QoS of bus messages except commit hints |
| `pi.mqtt_session_expiry_s` | `3600` | MQTT session expiry |
| `pi.mqtt_downlink_expiry_s` | `10` | Expiry of downlink requests |
| `pi.mqtt_rpc_expiry_s` | `5` | Expiry of outbox requests and replies |
| `pi.rpc_timeout_ms` | `3000` | API wait for the outbox before HTTP 503 |
| `pi.api_change_poll_ms` | `500` | API poll of the change log |
| `pi.sqlite_busy_timeout_ms` | `5000` | SQLite busy timeout |
| `pi.ws_heartbeat_ms` | `10000` | WebSocket heartbeat period |
| `pi.ws_dead_after_ms` | `25000` | Silence after which the client reconnects |
| `pi.ws_reconnect_min_ms` | `500` | First reconnect backoff |
| `pi.ws_reconnect_max_ms` | `5000` | Longest reconnect backoff |
| `pi.ws_max_lag_changes` | `500` | Changes a client may fall behind before resync |
| `pi.ws_stalled_heartbeats` | `2` | Heartbeats ahead of the client before resync |
| `pi.ws_close_unauthorized` | `4401` | WebSocket close code without a session |
| `pi.ws_close_replaced` | `4409` | WebSocket close code when a newer connection replaces this one |
| `pi.snapshot_trail_minutes` | `60` | Trail minutes in the snapshot |
| `pi.display_trail_default_minutes` | `30` | Trail minutes shown by default |
| `pi.trail_retention_days` | `30` | Trail point retention |
| `pi.packet_retention_days` | `30` | Packet and rejection log retention |
| `pi.changes_retention_hours` | `24` | Change log retention |
| `pi.purge_batch_rows` | `1000` | Rows per purge batch |
| `pi.session_idle_hours` | `12` | Operator session idle expiry |
| `pi.session_max_hours` | `24` | Operator session absolute expiry |
| `pi.login_failures_allowed` | `5` | Failed logins before throttling |
| `pi.login_failure_window_s` | `60` | Window for counting failed logins |
| `pi.login_lockout_initial_s` | `60` | First login lockout |
| `pi.login_lockout_max_s` | `900` | Longest login lockout |
| `pi.geofence_positions_min` | `4` | Fewest positions in a geofence ring |
| `pi.geofence_positions_max` | `200` | Most positions in a geofence ring |
| `pi.geofence_area_min_m2` | `100` | Smallest geofence area |
| `pi.geofence_area_max_m2` | `100000000` | Largest geofence area (100 km2) |
| `pi.geofence_name_max_chars` | `40` | Longest geofence name |
| `pi.clock_skew_warn_s` | `5` | Clock skew that triggers a warning |
| `pi.access_point_ip` | `"10.42.0.1"` | Address of the Pi on its access point |
| `pi.hostname` | `"fireteam.lan"` | Local DNS name of the dashboard |
| `pi.http_port` | `80` | API and dashboard port |
| `pi.wifi_channel` | `6` | Access point channel (2.4 GHz) |
| `pi.basemap_max_zoom` | `15` | Highest zoom level in the basemap extract |
<!-- constants-table:end -->
