# Phase 1 Plan: Security and Ordering

This document plans the six "Security and ordering" milestones of Phase 1 in [`plan.md`](plan.md).
It records the suggested decision for each milestone, a trade-off table against the option that was considered and not chosen, and how the decision supports the success metrics in [the proposal](Fireteam_Link_Implementation_Proposal.pdf).
It builds on [`phase1-radio-firmware-plan.md`](phase1-radio-firmware-plan.md), which fixes the packet layout, serial framing, radio profile, and retry timing.
Each decision becomes a record in [`decisions/`](decisions/), and the wire-level rules move into `protocol/spec.md`.

The code snippets illustrate shapes and interfaces only.
They follow the ESP-IDF C style of [`firmware/examples/button_triggered_imu_reading/`](../firmware/examples/button_triggered_imu_reading/) on the firmware side and the `commandpost` Python style on the Pi side.
They are not implementations, and nothing in this document is meant to be copied into the repository as-is.

## Contents

1. [Scope and inputs](#1-scope-and-inputs)
2. [Threat model](#2-threat-model)
3. [Deliverables](#3-deliverables)
4. [S1: Device identity and key provisioning](#4-s1-device-identity-and-key-provisioning)
5. [S2: Nonces and counters across restarts](#5-s2-nonces-and-counters-across-restarts)
6. [S3: Replay window and duplicate detection](#6-s3-replay-window-and-duplicate-detection)
7. [S4: Relay metadata protection](#7-s4-relay-metadata-protection)
8. [S5: Logical message IDs](#8-s5-logical-message-ids)
9. [S6: Ordering of delayed position samples](#9-s6-ordering-of-delayed-position-samples)
10. [How the decisions meet the success metrics](#10-how-the-decisions-meet-the-success-metrics)
11. [Effect on the radio and firmware plan](#11-effect-on-the-radio-and-firmware-plan)
12. [How the decisions will be validated](#12-how-the-decisions-will-be-validated)
13. [Work breakdown](#13-work-breakdown)
14. [Open questions](#14-open-questions)

## 1. Scope and inputs

### Milestones covered

- Define per-device key provisioning and identity.
- Define nonce and counter handling, including persistence across restarts.
- Define the replay window and duplicate detection rules.
- Decide how relay metadata is protected while letting relays forward traffic.
- Define the logical message ID scheme for urgent events and command deliveries.
- Decide how delayed or out-of-order position samples are ordered.

### Fixed inputs from the proposal

| Requirement | Source |
| --- | --- |
| Packets are protected with AES-GCM: mbedTLS on the trackers, `cryptography` on the Pi | Section 03, 04 |
| Ingest authenticates and decrypts packets, validates senders and message types, and tracks counters and duplicate IDs | Section 03, Pi ingest |
| Invalid or stale replay traffic produces no update | Section 03, Pi ingest |
| A recognized retry of a recorded urgent event can receive another acknowledgment | Section 03, Pi ingest |
| Retries keep a stable logical ID and remain eligible for relay as new transmission attempts | Interface design decisions |
| Application effects apply once per logical ID; duplicates of a recorded or accepted message are acknowledged again | Interface design decisions |
| Only a matching acknowledgment from the addressed tracker advances a command to acknowledged | Section 03, command outbox |
| Fresh tracker traffic refreshes last-seen; older fixes never replace newer ones; a no-fix update keeps the last valid position | Section 03, team state |
| A relay preserves the origin and destination of the end-to-end message | Section 03, relay behavior |

### Fixed inputs from the radio and firmware plan

| Input | Where it is defined |
| --- | --- |
| Header: `ver_type`, `net_id`, `src`, `dst`, 4-byte `counter` (authenticated as AAD), then `hop` and `last_hop` (not authenticated) | D1, common header |
| Body encrypted, followed by a full 16-byte GCM tag | D1 |
| `event_id` and `cmd_id` are 16-bit fields inside the encrypted body | D1, bodies |
| `fix_time` (GNSS UTC seconds) in `STATUS`, `SOS`, and `MAN_DOWN` | D1, bodies |
| The gateway never decrypts; keys exist only on the trackers and the Pi | D2 |
| Relays rebroadcast once, with a seen cache keyed by `(src, counter)` and a hop limit of two | D4 |
| Every transmission attempt, including retries, uses a new `counter` | D4 |

### Out of scope

- Operator access control on the Pi and the browser belongs to the "Pi and browser" milestones.
- Jamming, GNSS spoofing, and compromise of the Pi itself are not defended against in Phase 1; section 2 lists them as accepted risks.
- Flash encryption stays off on every board until Phase 12, when the field trackers get a field build that enables flash and NVS encryption (S1).

## 2. Threat model

### Adversary

Someone within radio range with their own 915 MHz LoRa radio, who knows the protocol and the network ID.
They can listen to all traffic, record and replay packets, inject packets, and modify packets in flight by jamming the original and retransmitting a changed copy.
They may also obtain a single tracker, for example a lost one, and read its flash.

### Security goals

| Goal | Meaning for Fireteam Link |
| --- | --- |
| Confidentiality | Positions, status, events, and command text cannot be read off the air |
| Authenticity | The Pi only accepts data from provisioned trackers, and a tracker only accepts commands and acknowledgments from the Pi |
| Integrity | Any change to the protected header fields or the body is detected |
| Freshness | A recorded packet cannot be replayed to create an alert, move a marker, refresh last-seen, or show a command again |
| Containment | A captured tracker exposes only its own traffic and can be revoked without touching the other trackers |

### Accepted residual risks

| Risk | Why it is accepted in Phase 1 |
| --- | --- |
| Header fields and packet length are visible, so an eavesdropper can tell that tracker 2 sent an SOS | Hiding them needs a separate header key and padding to one size; the evaluation does not need it |
| Jamming can block delivery | No protocol design prevents it; retries and relays limit the effect of short interference |
| A captured tracker's key lets an attacker impersonate that tracker until it is revoked | Per-device keys contain the damage; flash and NVS encryption protect the field trackers from Phase 12 |
| GNSS spoofing produces wrong positions that are still authentic | Out of scope for the proposal |
| A compromised Pi exposes every key | The Pi is the trust anchor of the system |

## 3. Deliverables

| Deliverable | Path |
| --- | --- |
| Decision record per decision (S1 to S6), numbered after the radio and firmware records | `docs/decisions/0007-key-provisioning.md` to `docs/decisions/0012-sample-ordering.md` |
| Security section of the protocol specification: nonce, AAD, replay rules, ID rules, ordering rules | `protocol/spec.md` |
| Crypto, replay, and ordering test vectors | `protocol/test-vectors/*.json` |
| Provisioning procedure and tool specification | `deploy/provisioning/README.md` |

## 4. S1: Device identity and key provisioning

### Decision: one AES-128 key per tracker, delivered in a read-only NVS partition, generated on the Pi

**Identity.**
Every device has a 1-byte ID: `0x00` is the command post and `0x01` to `0xFD` are trackers.
The ID, the team's `net_id`, the key, and a key version live in the tracker's provisioning data, not in the firmware image, so every tracker runs the same binary.
A tracker without provisioning data shows "Not provisioned" on its display and never transmits.

**Keys.**
Each tracker has its own random 128-bit AES-GCM key, shared only with the Pi.
The same key protects both directions; the nonce separates them (S2).
There is no team-wide key, so there is no encrypted broadcast: a message for several trackers is sent as one copy per recipient, which is already how the outbox delivers commands.
`dst = 0xFF` is therefore never used for encrypted traffic.

**Key version.**
Each provisioning run increments a 16-bit `key_ver` for that device.
Counter state and logical IDs are tied to `key_ver`, so a new key always starts a fresh nonce and ID space (S2, S5).

**Generation and storage.**

- The provisioning tool runs on the Pi, with the tracker connected to the Pi over USB, so keys are generated on the Pi and never exist on a laptop.
- Keys come from the operating system's secure random generator (`secrets.token_bytes(16)`).
- The Pi stores keys in a keystore file readable only by the ingest service user (mode `0600`), outside the repository.
  The repository already ignores `deploy/provisioning/keys/` for any local working files.
- The tracker receives its key in a dedicated `fl_keys` NVS partition marked `readonly` in the partition table, so the running firmware can read it but not change it.
  Counter and ID state live in the normal `nvs` partition, separate from the key.

**Revocation.**
Disabling a device in the keystore makes ingest reject everything from that `src` and makes the outbox refuse to address it.
Re-provisioning issues a new key and a new `key_ver`.

```
# firmware/tracker/partitions.csv (illustrative)
# Name,   Type, SubType, Offset, Size,   Flags
nvs,      data, nvs,     ,       0x6000,
phy_init, data, phy,     ,       0x1000,
factory,  app,  factory, ,       2M,
fl_keys,  data, nvs,     ,       0x3000, readonly
```

```
# deploy/provisioning/keys/tracker-02.csv (generated on the Pi, never committed)
key,type,encoding,value
fl_id,namespace,,
net_id,data,u8,1
dev_id,data,u8,2
key_ver,data,u16,3
aes_key,data,hex2bin,<32 hex characters from secrets.token_bytes(16)>
```

```
# Provisioning steps the tool automates (illustrative)
python $IDF_PATH/components/nvs_flash/nvs_partition_generator/nvs_partition_gen.py \
    generate tracker-02.csv tracker-02-keys.bin 0x3000
python $IDF_PATH/components/partition_table/parttool.py --port /dev/ttyACM0 \
    write_partition --partition-name fl_keys --input tracker-02-keys.bin --ignore-readonly
# then: add or update device 2 in the Pi keystore with the same key and key_ver,
# and delete tracker-02.csv and tracker-02-keys.bin
```

```c
// firmware/tracker/main/identity.c (illustrative shape only)
typedef struct {
  uint8_t net_id;
  uint8_t dev_id;
  uint16_t key_ver;
  uint8_t key[16];
} fl_identity_t;

esp_err_t identity_load(fl_identity_t *id) {
  ESP_RETURN_ON_ERROR(nvs_flash_init_partition("fl_keys"), TAG, "fl_keys partition");

  nvs_handle_t h;
  ESP_RETURN_ON_ERROR(nvs_open_from_partition("fl_keys", "fl_id", NVS_READONLY, &h), TAG,
                      "not provisioned");

  size_t key_len = sizeof(id->key);
  esp_err_t ret = nvs_get_u8(h, "net_id", &id->net_id);
  if (ret == ESP_OK) {
    ret = nvs_get_u8(h, "dev_id", &id->dev_id);
  }
  if (ret == ESP_OK) {
    ret = nvs_get_u16(h, "key_ver", &id->key_ver);
  }
  if (ret == ESP_OK) {
    ret = nvs_get_blob(h, "aes_key", id->key, &key_len);
  }
  nvs_close(h);

  if (ret != ESP_OK || key_len != sizeof(id->key) || id->dev_id == 0x00 || id->dev_id >= 0xFE) {
    return ESP_ERR_INVALID_STATE; // shown as "Not provisioned"; the radio stays silent
  }
  return ESP_OK;
}
```

```python
# commandpost/src/fireteam_link/ingest/keystore.py (illustrative shape only)
from dataclasses import dataclass

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


@dataclass(frozen=True)
class DeviceKey:
    dev_id: int
    key_ver: int
    aead: AESGCM
    enabled: bool


class Keystore:
    """Loaded at startup from a 0600 file outside the repository."""

    def get(self, dev_id: int) -> DeviceKey | None:
        """Returns None for unknown devices; callers treat disabled devices the same way."""
        ...
```

### Trade-offs (for reference)

| Aspect | Per-device keys (chosen) | One team-wide key |
| --- | --- | --- |
| A captured tracker exposes | Its own traffic only | All traffic, and lets the attacker impersonate any tracker and the Pi |
| Revocation | Disable one device in the keystore | Re-key every device |
| A command ACK proves the addressed tracker accepted it | Yes, only that tracker and the Pi hold the key | No, any team member could forge it |
| Relays can verify packets before forwarding | No | Yes |
| Encrypted broadcast | Not possible; one copy per recipient, as the outbox already does | One packet for all trackers |
| Pi key lookup | By `src`, one dictionary lookup | Single key |

| Aspect | Read-only NVS partition per device (chosen) | Key compiled into the firmware |
| --- | --- | --- |
| Firmware images | One image for all trackers | One build per tracker |
| Keys in build artifacts and CI | Never | In every build directory and binary |
| Re-keying | Rewrite one small partition | Rebuild and reflash |
| Runtime protection | Firmware cannot overwrite the key | Same, but the key is also in the app image |

| Aspect | Flash encryption off until Phase 12 (chosen for development) | Flash and NVS encryption on (chosen for the Phase 12 field trackers) |
| --- | --- | --- |
| Key exposure from a captured tracker | Readable with a USB cable and `esptool` | Protected by eFuse keys |
| Development workflow | Unchanged | eFuses are burned irreversibly; release mode blocks plain reflashing |
| Risk of bricking development boards | None | Real during bring-up |
| Damage if a key leaks | One tracker, until revoked (per-device keys) | Same |

### How S1 supports the success metrics

- **Man-down and SOS false alerts:** only provisioned trackers can create events, so an outsider cannot inject a false man-down that would count against the "at most 1 false alert" target.
- **Alert latency:** the key is loaded once at boot, and the Pi finds a key with one lookup by `src`, so identity adds no measurable time to the 3 s and 6 s budgets.
- **Field evaluation logistics:** one firmware image for all trackers means a swapped or reflashed tracker keeps its identity, so tracker logs and command-post records stay comparable across the evaluation.

## 5. S2: Nonces and counters across restarts

### Decision: deterministic nonces from the header, 32-bit counters reserved in blocks

**Nonce.**
The 12-byte GCM nonce is built from fields the receiver already has, so it is never transmitted:

| Bytes | Content |
| --- | --- |
| 0 | Direction: `0x01` uplink (tracker to Pi), `0x02` downlink (Pi to tracker) |
| 1 | `net_id` |
| 2 | `src` |
| 3 | `dst` |
| 4 to 7 | Zero |
| 8 to 11 | `counter`, little-endian |

The direction byte matters because one key protects both directions.
Uplink counters come from the tracker and downlink counters from the Pi, so both start near 1, and without the direction byte the same nonce could occur under the same key, which breaks GCM.
With it, a nonce repeats only if one side reuses a counter under the same key, and the rules below rule that out.

**AAD.**
The first 8 header bytes (`ver_type`, `net_id`, `src`, `dst`, `counter`) are the additional authenticated data.
`hop` and `last_hop` are excluded so relays can change them (S4).

**Counters.**

- Each tracker keeps one 32-bit uplink counter for every packet it originates, including retries and acknowledgments.
- The Pi keeps one 32-bit downlink counter per tracker.
- Counters start at 1, increase by one per transmission, and never wrap: at one packet per second, 2^32 lasts over a century.
  A counter that reaches its limit stops transmitting and requires a new key.
- Relayed copies keep the original counter, nonce, and ciphertext; relays never re-encrypt.

**Persistence on the tracker.**
Writing flash on every packet would cost time on the transmit path and wear the flash, so counters are reserved in blocks:

1. NVS stores a high-water mark: the first counter value not yet reserved.
2. At boot the tracker reads it, writes a new mark 256 higher, commits, and only then uses values from the reserved block.
3. When three quarters of a block are used, the next block is reserved in the background, so the transmit path almost never waits for flash.
4. After a crash or power loss, the tracker restarts from the stored mark and skips the unused rest of the old block, so no value is ever used twice.

The stored state also records `key_ver`.
If it differs from the provisioned `key_ver`, the counter restarts at 1, because a new key means a fresh nonce space.

**Persistence on the Pi.**
The downlink counter is incremented in SQLite and committed in the same transaction that records the send attempt, before the packet goes to the gateway.
Downlink traffic is light, so a write per packet is cheap and needs no block reservation.

```c
// firmware/common/include/fl/crypto.h (illustrative shape only)
#define FL_NONCE_LEN 12
#define FL_AAD_LEN 8 // ver_type, net_id, src, dst, counter
#define FL_DIR_UPLINK 0x01
#define FL_DIR_DOWNLINK 0x02

void fl_build_nonce(uint8_t nonce[FL_NONCE_LEN], uint8_t dir, const fl_header_t *h);

// Encrypts the body in place and writes the tag after it.
// pkt holds the encoded header followed by body_len bytes of plaintext.
int fl_seal(mbedtls_gcm_context *gcm, uint8_t dir, uint8_t *pkt, size_t body_len) {
  fl_header_t h;
  fl_parse_header(pkt, &h);
  uint8_t nonce[FL_NONCE_LEN];
  fl_build_nonce(nonce, dir, &h);
  uint8_t *body = pkt + FL_HEADER_LEN;
  return mbedtls_gcm_crypt_and_tag(gcm, MBEDTLS_GCM_ENCRYPT, body_len, nonce, sizeof(nonce),
                                   pkt, FL_AAD_LEN, body, body, FL_TAG_LEN, body + body_len);
}

// Verifies the tag and decrypts into out. Returns MBEDTLS_ERR_GCM_AUTH_FAILED on any tampering.
int fl_open(mbedtls_gcm_context *gcm, uint8_t dir, const uint8_t *pkt, size_t pkt_len,
            uint8_t *out) {
  fl_header_t h;
  fl_parse_header(pkt, &h);
  uint8_t nonce[FL_NONCE_LEN];
  fl_build_nonce(nonce, dir, &h);
  size_t body_len = pkt_len - FL_HEADER_LEN - FL_TAG_LEN;
  const uint8_t *body = pkt + FL_HEADER_LEN;
  return mbedtls_gcm_auth_decrypt(gcm, body_len, nonce, sizeof(nonce), pkt, FL_AAD_LEN,
                                  body + body_len, FL_TAG_LEN, body, out);
}
```

```c
// firmware/tracker/main/counters.c (illustrative shape only)
#define FL_CTR_BLOCK 256

typedef struct {
  nvs_handle_t nvs;    // namespace "fl_ctr" in the default nvs partition
  uint32_t next;       // next counter to use
  uint32_t reserved;   // first value not yet reserved in flash
} fl_counter_t;

static esp_err_t reserve_block(fl_counter_t *c) {
  uint32_t mark = c->reserved + FL_CTR_BLOCK;
  ESP_RETURN_ON_ERROR(nvs_set_u32(c->nvs, "up_mark", mark), TAG, "store mark");
  ESP_RETURN_ON_ERROR(nvs_commit(c->nvs), TAG, "commit mark"); // committed before any use
  c->reserved = mark;
  return ESP_OK;
}

esp_err_t counter_init(fl_counter_t *c, uint16_t key_ver) {
  ESP_RETURN_ON_ERROR(nvs_open("fl_ctr", NVS_READWRITE, &c->nvs), TAG, "open");
  uint16_t stored_ver = 0;
  uint32_t mark = 1;
  nvs_get_u16(c->nvs, "key_ver", &stored_ver);
  if (stored_ver == key_ver) {
    nvs_get_u32(c->nvs, "up_mark", &mark); // everything below mark may have been used
  } else {
    // New key: reset the mark first, then record the version. A power cut between the
    // two writes only repeats this reset on the next boot, before anything is sent.
    ESP_RETURN_ON_ERROR(nvs_set_u32(c->nvs, "up_mark", 1), TAG, "reset mark");
    ESP_RETURN_ON_ERROR(nvs_set_u16(c->nvs, "key_ver", key_ver), TAG, "store version");
    ESP_RETURN_ON_ERROR(nvs_commit(c->nvs), TAG, "commit");
  }
  c->next = mark;
  c->reserved = mark;
  return reserve_block(c);
}

// Called by the radio task for every packet it originates.
esp_err_t counter_take(fl_counter_t *c, uint32_t *out) {
  if (c->next >= c->reserved) {
    ESP_RETURN_ON_ERROR(reserve_block(c), TAG, "reserve"); // rare: background refill fell behind
  }
  if (c->next == UINT32_MAX) {
    return ESP_ERR_INVALID_STATE; // exhausted: needs a new key
  }
  *out = c->next++;
  if (c->reserved - c->next < FL_CTR_BLOCK / 4) {
    app_request_counter_refill(); // the app task calls reserve_block() off the transmit path
  }
  return ESP_OK;
}
```

```python
# commandpost/src/fireteam_link/ingest/crypto.py (illustrative shape only)
UPLINK, DOWNLINK = 0x01, 0x02
AAD_LEN, HEADER_LEN = 8, 10


def build_nonce(direction: int, header: Header) -> bytes:
    return bytes((direction, header.net_id, header.src, header.dst, 0, 0, 0, 0)) + header.counter.to_bytes(
        4, "little"
    )


def open_uplink(key: DeviceKey, packet: bytes, header: Header) -> bytes:
    """Raises cryptography.exceptions.InvalidTag if anything protected was changed."""
    return key.aead.decrypt(build_nonce(UPLINK, header), packet[HEADER_LEN:], packet[:AAD_LEN])
```

```python
# commandpost/src/fireteam_link/storage (illustrative shape only)
def take_downlink_counter(db: sqlite3.Connection, dev_id: int) -> int:
    # Runs inside the transaction that records the send attempt, so the counter is
    # durable before the packet reaches the gateway.
    row = db.execute(
        "UPDATE device_link_state SET downlink_next = downlink_next + 1 "
        "WHERE dev_id = ? RETURNING downlink_next - 1",
        (dev_id,),
    ).fetchone()
    return int(row[0])
```

### Trade-offs (for reference)

| Aspect | Counter-derived nonce, block reservation (chosen) | Random 96-bit nonce sent in every packet |
| --- | --- | --- |
| Bytes on air | None extra; the counter is already in the header | 12 more bytes per packet, about 15 ms more airtime for a `STATUS` at SF9 / 500 kHz |
| Persistence needed | Counter mark in NVS, one write per 256 packets | None for the nonce, but a counter is still needed for replay detection |
| Nonce uniqueness | Guaranteed by construction | Probabilistic; safe for far more packets than this system sends |
| Failure mode | Lost NVS state with the same key could repeat nonces; tying state to `key_ver` and re-keying after a flash erase prevents it | No dependency on stored state |

| Aspect | Reserve blocks of 256 (chosen) | Write the counter on every packet |
| --- | --- | --- |
| Flash writes per day at a 10 s cadence | About 35 | About 9,000 |
| Time on the transmit path | Almost never waits for flash | An NVS commit (milliseconds, more during a page erase) on every packet |
| Counter values lost per reboot | Up to 256, out of 4 billion | None |

### How S2 supports the success metrics

- **Alert latency:** the SOS path never waits for flash in normal operation, and AES-GCM on a packet of under 100 bytes takes well under a millisecond on the ESP32-S3's AES hardware and on the Pi, so the 3 s and 6 s budgets are untouched.
- **Battery life:** about 35 small flash writes a day and hardware AES add no measurable drain against the 12 h target.
- **Packet delivery and relay effectiveness:** nonces need no extra bytes, so airtime stays at the 72 ms `STATUS` figure the radio plan budgeted, and every retry gets a new counter, which keeps it eligible for relay.

## 6. S3: Replay window and duplicate detection

### Decision: authenticate first, then a 64-packet sliding window per device and direction, persisted on both ends

Duplicates are handled at two layers:

| Layer | Key | Catches | Response |
| --- | --- | --- | --- |
| Transmission | `(device, direction, counter)` | The same transmission received twice (direct and relayed copies), and replays of recorded packets | Drop silently |
| Application | Logical ID (S5) | A retry of a message already recorded or accepted | No new effect, acknowledge again |

**The window.**
For each tracker the Pi keeps the highest accepted uplink counter and a 64-bit bitmap of which of the 64 counters below it were accepted, in the style of the IPsec anti-replay window (RFC 4303).
A counter is new if it is above the highest, or inside the window and not yet marked.
A counter below the window is stale.
Each tracker keeps the same structure for downlink counters from the Pi.

A strictly increasing rule would be simpler, but it would drop legitimate packets: the direct copy of transmission N+1 can arrive before the relayed copy of transmission N, and N could be an SOS retry.
Retries are at least 1.5 s apart and a relay adds at most about 0.5 s, so the reordering in practice spans a few packets; 64 leaves a wide margin at 8 bytes of state.

**Processing order on the Pi.**
State changes only after authentication, so a forged packet can never move the window, refresh last-seen, or block real traffic:

1. Check structure: length, version, `net_id`, a known type whose body length matches.
2. Check sender and direction: `src` must be an enabled tracker, `dst` must be `0x00`, and the type must be an uplink type.
3. Pre-check the window without changing it, and drop duplicates and stale counters before spending time on decryption.
4. Decrypt and verify the tag; on failure, count it and drop.
5. Mark the counter in the window and commit the window to SQLite.
6. Validate body fields (ranges, `text_len`, coordinates).
7. Apply the logical-ID rules (S5), then publish on the bus with the Pi's receive timestamp.

Only packets that pass step 5 count as fresh traffic for last-seen and communications loss.
A replayed packet therefore cannot make a silent tracker look alive.

**Persistence.**
The Pi commits the window for a device with every accepted packet, which is at most a few writes per second for three trackers.
Each tracker writes its downlink window to NVS when it accepts a downlink packet; those are commands and acknowledgments, so the writes are rare.
After a restart on either side, packets recorded before the restart are still rejected.
When `key_ver` changes, the window for that device is reset together with the counters.

```c
// firmware/common/include/fl/replay.h (illustrative shape only)
#define FL_REPLAY_WINDOW 64

typedef struct {
  uint32_t highest; // highest accepted counter, 0 before the first packet
  uint64_t seen;    // bit i set: counter (highest - i) was accepted
} fl_replay_t;

typedef enum { FL_REPLAY_NEW, FL_REPLAY_DUPLICATE, FL_REPLAY_STALE } fl_replay_result_t;

// Pure check, safe to call before decryption.
static inline fl_replay_result_t fl_replay_check(const fl_replay_t *w, uint32_t ctr) {
  if (ctr == 0) {
    return FL_REPLAY_STALE; // counters start at 1
  }
  if (ctr > w->highest) {
    return FL_REPLAY_NEW;
  }
  uint32_t age = w->highest - ctr;
  if (age >= FL_REPLAY_WINDOW) {
    return FL_REPLAY_STALE;
  }
  return ((w->seen >> age) & 1u) ? FL_REPLAY_DUPLICATE : FL_REPLAY_NEW;
}

// Call only after the tag verified.
static inline void fl_replay_accept(fl_replay_t *w, uint32_t ctr) {
  if (ctr > w->highest) {
    uint32_t shift = ctr - w->highest;
    w->seen = (shift >= FL_REPLAY_WINDOW) ? 0 : (w->seen << shift);
    w->seen |= 1u;
    w->highest = ctr;
  } else {
    w->seen |= (uint64_t)1 << (w->highest - ctr);
  }
}
```

```python
# commandpost/src/fireteam_link/ingest/pipeline.py (illustrative shape only)
def handle_uplink(packet: bytes, rx: RadioRx) -> None:
    header = parse_header(packet)  # step 1: raises Malformed
    key = keystore.get(header.src)
    if key is None or not key.enabled or header.dst != COMMAND_POST or header.type not in UPLINK_TYPES:
        return stats.reject("sender_or_direction")  # step 2

    link = link_state.get(header.src)
    verdict = link.window.check(header.counter)  # step 3: no state change
    if verdict is not Replay.NEW:
        return stats.reject(verdict.name.lower())  # duplicate copy or stale replay: no update

    try:
        body = open_uplink(key, packet, header)  # step 4
    except InvalidTag:
        return stats.reject("auth_failed")

    link.window.accept(header.counter)  # step 5
    link_state.commit(header.src, link)  # durable before any effect

    message = decode_body(header, body)  # step 6: raises Malformed
    path = Path(hop_count=header.hop_count, last_hop=header.last_hop)  # untrusted, diagnostics only
    apply_and_publish(message, received_at=rx.received_at, path=path)  # step 7
```

### Trade-offs (for reference)

| Aspect | 64-packet sliding window (chosen) | Strictly increasing counter |
| --- | --- | --- |
| Relayed packet arriving after a newer direct one | Accepted if not seen | Dropped, even if it is a distinct SOS retry |
| Duplicate copies of one transmission | Dropped by the bitmap | Dropped |
| State per device and direction | 12 bytes | 4 bytes |
| Logic to test | Shift and bitmap edge cases | One comparison |

| Aspect | Authenticate before updating state (chosen) | Update the window before decrypting |
| --- | --- | --- |
| Forged packet with a huge counter | Rejected at the tag check; window unchanged | Pushes the window forward and makes all real traffic look stale |
| Cost | One AES-GCM operation per new-looking packet | Saves that operation on forgeries only |

### How S3 supports the success metrics

- **Packet delivery (at least 90% at 300 m) and relay effectiveness (at least 90%):** reordered relayed copies are accepted rather than dropped, and duplicate copies are removed exactly, so every distinct transmission counts once in delivery statistics.
- **Alert latency:** a relayed SOS that overtakes or trails a direct copy is never discarded by the window, so the first copy to arrive triggers the alert.
- **Man-down accuracy:** replays cannot create alerts, and last-seen only refreshes on authenticated fresh traffic, so communications-loss alerts stay truthful.

## 7. S4: Relay metadata protection

### Decision: end-to-end fields authenticated, hop fields unauthenticated and treated as untrusted diagnostics, relays bounded structurally

Relays hold only their own key, so they cannot verify or re-protect another tracker's packet.
The protection is split instead:

| Field | Protection | Who may change it |
| --- | --- | --- |
| `ver_type`, `net_id`, `src`, `dst`, `counter` | AAD, verified end to end | Nobody |
| Body | Encrypted and authenticated | Nobody |
| `hop` (`hop_count`, `hop_limit`) | None | Relays increment `hop_count` |
| `last_hop` | None | Each transmitter writes its own ID |

Because `src`, `dst`, and `counter` are authenticated, a relay cannot change who sent a message or whom it is for, which is the proposal's requirement that relays preserve origin and destination.

**What an attacker can do with the hop fields, and why it is bounded:**

| Tampering | Effect | Bound |
| --- | --- | --- |
| Raise `hop_count` to the limit | That copy is not relayed further | Same effect as jamming that copy; retries and the direct path still work |
| Lower `hop_count` | One extra rebroadcast of that copy | Each relay's seen cache allows only one rebroadcast per `(src, counter)` |
| Change `last_hop` | Wrong path in diagnostics | The Pi never uses it for decisions |
| Inject junk with a valid-looking header | Each relay rebroadcasts it once | Per-sender rate limit below; the Pi rejects it at the tag check |

**Relay eligibility rules,** checked on the header only, in this order:

1. The version is known, `net_id` matches, and the packet length fits the declared type.
2. `src` and `dst` are not this tracker, and `dst` is not `0xFF`.
3. `hop_count < hop_limit` and `hop_limit <= 2`.
4. `(src, counter)` is not in the seen cache.
5. The rate limit for `(src, dst)` has a token: a bucket of 6 that refills at one per second.
   Legitimate traffic peaks at roughly one packet per second per pair (an SOS retry every 1.5 s or more, plus status and acknowledgments), so the bucket never limits real traffic.

**Pi use of hop fields.**
`hop_count` and `last_hop` are recorded with each message as path diagnostics for the relay-effectiveness analysis, but they are labeled untrusted and never affect state, alerts, or acknowledgments.

```c
// firmware/tracker/main/relay.c (illustrative shape only)
bool relay_eligible(const uint8_t *pkt, size_t len, const fl_identity_t *self,
                    fl_seen_cache_t *seen, fl_relay_budget_t *budget, int64_t now_us) {
  fl_header_t h;
  if (!fl_parse_header_checked(pkt, len, &h) || h.net_id != self->net_id) {
    return false; // unknown version, wrong network, or length not valid for the type
  }
  if (h.src == self->dev_id || h.dst == self->dev_id || h.dst == FL_ADDR_BROADCAST) {
    return false; // our own packet, one addressed to us, or not relayable
  }
  if (h.hop_count >= h.hop_limit || h.hop_limit > FL_HOP_LIMIT) {
    return false;
  }
  if (!fl_seen_cache_insert(seen, h.src, h.counter, now_us)) {
    return false; // already relayed this transmission
  }
  return fl_relay_budget_take(budget, h.src, h.dst, now_us); // 6-token bucket, 1 per second
}
```

### Trade-offs (for reference)

| Aspect | Unauthenticated hop fields with structural limits (chosen) | Team-wide relay key with an 8-byte MAC over the hop fields |
| --- | --- | --- |
| Bytes on air | None extra | 8 more per packet, about 10 ms more airtime for a `STATUS` at SF9 / 500 kHz |
| Relays can drop forgeries before rebroadcast | No; bounded by seen cache and rate limit | Yes |
| Keys on every tracker | Own key only | Own key plus a shared relay key; one captured tracker breaks the relay MAC for all |
| Hop counts trustworthy at the Pi | No, diagnostics only | Yes, unless a tracker is captured |
| Relay processing time | Microseconds, no crypto | One MAC check and one MAC update per relayed packet |

### How S4 supports the success metrics

- **Relay effectiveness (at least 90%):** relays need no keys and no crypto, so every eligible packet, including every retry with its new counter, is rebroadcast; the rate limit sits above legitimate peaks.
- **Relayed alert latency (under 6 s):** relay processing is a header check measured in microseconds, so the relayed path cost stays at airtime plus the 100 to 400 ms relay wait from the radio plan.
- **Packet delivery:** no extra bytes on air, so the airtime and collision figures in the radio plan still hold.

## 8. S5: Logical message IDs

### Decision: 16-bit IDs per tracker and key version, reserved in blocks off the SOS path, deduplicated with a recency rule

**Urgent events (`SOS`, `MAN_DOWN`).**

- Each tracker allocates `event_id` values from one 16-bit sequence shared by both event types, starting at 1 for each `key_ver`.
- IDs are reserved in blocks of 16 in NVS at boot and refilled in the background, like counters (S2), so creating an SOS never waits for flash.
  If a write fails, the tracker still sends the event with the next ID in RAM; an SOS is never delayed or blocked by storage.
- Every retry of an event carries the same `event_id` and `event_type` with a new `counter` (S2), so relays forward it and the Pi recognizes it.
- The Pi records each event once, keyed by `(dev_id, key_ver, event_id)`.
  A copy with a known key counts as a retry if the previous copy arrived less than 10 minutes earlier.
  Retries come at most 15 s apart, so this covers every real retry, and a reused ID after a wrap of 65,535 events is treated as a new event.
- For a new event the Pi creates the alert and sends `EVENT_ACK`; for a recognized retry it only sends `EVENT_ACK` again, as the proposal requires.
- The tracker stops retrying only when an authenticated `EVENT_ACK` matches both `event_id` and `event_type` of the active event.
  Because `EVENT_ACK` is encrypted under that tracker's key, an outsider cannot stop an SOS from retrying.

**Commands (`COMMAND`, `COMMAND_ACK`).**

- The Pi's outbox allocates `cmd_id` per recipient and `key_ver`, increasing by one per command, stored in SQLite.
  Every attempt to deliver the same command repeats its `cmd_id` with a new downlink counter.
- The tracker keeps a 64-entry window over accepted `cmd_id` values, the same structure as the replay window in S3, persisted in NVS.
  A new `cmd_id` is shown to the wearer and acknowledged with `result = 0`; a repeat is acknowledged with `result = 1` and not shown again.
- The outbox marks a delivery acknowledged only for an authenticated `COMMAND_ACK` from the addressed tracker with a matching `cmd_id`.
  Since only that tracker and the Pi hold the key, a match proves that tracker accepted the message.
- The 16-bit space allows 65,535 commands per tracker and key; the outbox warns well before that and asks for re-provisioning.

```c
// firmware/tracker/main/events.c (illustrative shape only)
#define FL_EVENT_ID_BLOCK 16

typedef struct {
  nvs_handle_t nvs;  // namespace "fl_ctr", next to the counter mark
  uint16_t next;
  uint16_t reserved; // first ID not yet reserved in flash
} fl_event_ids_t;

// Never blocks on flash: the block was reserved at boot or by the background refill.
uint16_t event_id_take(fl_event_ids_t *ids) {
  uint16_t id = ids->next;
  ids->next = (ids->next == 0xFFFF) ? 1 : ids->next + 1;
  if ((uint16_t)(ids->reserved - ids->next) < FL_EVENT_ID_BLOCK / 4) {
    app_request_event_id_refill(); // reserves the next block off the SOS path
  }
  return id;
}
```

```python
# commandpost/src/fireteam_link/state/events.py (illustrative shape only)
RETRY_HORIZON = timedelta(minutes=10)


def record_urgent(db: sqlite3.Connection, key: DeviceKey, event: UrgentEvent, received_at: datetime) -> bool:
    """Returns True for a new event. The caller sends EVENT_ACK in both cases."""
    with db:
        row = db.execute(
            "SELECT last_received_at FROM urgent_events WHERE dev_id = ? AND key_ver = ? AND event_id = ?",
            (key.dev_id, key.key_ver, event.event_id),
        ).fetchone()
        if row is not None and received_at - row[0] < RETRY_HORIZON:
            db.execute(
                "UPDATE urgent_events SET last_received_at = ?, copies = copies + 1 "
                "WHERE dev_id = ? AND key_ver = ? AND event_id = ?",
                (received_at, key.dev_id, key.key_ver, event.event_id),
            )
            return False  # recognized retry: acknowledge again, no new alert
        db.execute(
            "INSERT OR REPLACE INTO urgent_events "
            "(dev_id, key_ver, event_id, event_type, first_received_at, last_received_at, copies) "
            "VALUES (?, ?, ?, ?, ?, ?, 1)",
            (key.dev_id, key.key_ver, event.event_id, event.event_type, received_at, received_at),
        )
        return True
```

### Trade-offs (for reference)

| Aspect | Persistent 16-bit IDs with block reservation (chosen) | 32-bit ID equal to the counter of the first attempt |
| --- | --- | --- |
| Packet layout | Unchanged from the radio plan | `SOS`, `MAN_DOWN`, `EVENT_ACK`, `COMMAND`, `COMMAND_ACK` grow by 2 bytes |
| Extra persistent state on the tracker | One small block mark | None; the counter is already persistent |
| Uniqueness | Per key, with a recency rule for the theoretical wrap | Unique for the life of the key by construction |
| Readability in logs and on the dashboard | Small numbers per tracker | Large numbers that jump |

| Aspect | Recency rule for urgent retries (chosen) | Treat every known ID as a retry forever |
| --- | --- | --- |
| Reused ID after a wrap or storage fault | Becomes a new alert after 10 minutes | Suppressed permanently, so a real SOS could be lost |
| Dependence on the Pi clock | Needs the Pi clock not to jump by many minutes during a deployment | None |

### How S5 supports the success metrics

- **Man-down (at least 90% detected, at most 1 false alert):** retries of one fall never become extra alerts, so the false-alert count reflects the detector, not the radio.
- **Alert latency:** creating an event never waits for flash, and every retry is acknowledged, so a tracker whose first acknowledgment was lost stops retrying after the next exchange.
- **Command delivery status:** an acknowledgment can only come from the addressed tracker, so the dashboard's per-recipient status is exact.

## 9. S6: Ordering of delayed position samples

### Decision: order positions by GNSS sample time, never by arrival

The position sample time is `fix_time`, set by the tracker from the GNSS fix and protected inside the encrypted body.
The Pi applies these rules to every authenticated `STATUS`, `SOS`, and `MAN_DOWN`:

| Case | Marker | Trail | Geofences | Last-seen |
| --- | --- | --- | --- | --- |
| `FIX_VALID` not set (`fix_time = 0`) | Unchanged | Unchanged | Not evaluated | Refreshed |
| `fix_time` newer than the current marker | Moves | Point added | Evaluated | Refreshed |
| `fix_time` equal to an existing sample | Unchanged | Unchanged (same sample reported again) | Not evaluated | Refreshed |
| `fix_time` older than the current marker | Unchanged | Point inserted at its time | Not evaluated | Refreshed |

- Geofences are evaluated only when the marker moves forward, so a late sample can never flip membership backwards and raise a false entry or exit alert.
- Equal `fix_time` means the GNSS did not produce a new fix between reports, so the sample is not added twice.
- The Pi's own clock is used only for receive timestamps, last-seen, and communications-loss timing.
  It is never compared with `fix_time`, so an offline Pi with a wrong clock cannot reorder positions.
- The tracker sets `FIX_VALID` and `fix_time` only when the GNSS reports both a valid fix and a valid date and time.

```python
# commandpost/src/fireteam_link/state/positions.py (illustrative shape only)
class PositionOutcome(Enum):
    NO_FIX = auto()
    NEW_LATEST = auto()  # move marker, add trail point, evaluate geofences
    SAME_SAMPLE = auto()
    LATE_SAMPLE = auto()  # trail only


def classify_position(current: TrackerPosition | None, fix: Fix) -> PositionOutcome:
    if not fix.valid:
        return PositionOutcome.NO_FIX
    if current is None or fix.fix_time > current.fix_time:
        return PositionOutcome.NEW_LATEST
    if fix.fix_time == current.fix_time:
        return PositionOutcome.SAME_SAMPLE
    return PositionOutcome.LATE_SAMPLE
```

```sql
-- Trail points are keyed by sample time, so late samples land in order and repeats are ignored.
CREATE TABLE trail_points (
    dev_id      INTEGER NOT NULL,
    fix_time    INTEGER NOT NULL,  -- GNSS UTC seconds from the tracker
    lat_e7      INTEGER NOT NULL,
    lon_e7      INTEGER NOT NULL,
    received_at TEXT    NOT NULL,  -- Pi clock, for latency analysis only
    PRIMARY KEY (dev_id, fix_time)
);
```

### Trade-offs (for reference)

| Aspect | Order by GNSS `fix_time` (chosen) | Order by `counter` |
| --- | --- | --- |
| Meaning | When the position was measured | When the packet was sent |
| `SOS` carrying an older last-known fix | Correctly treated as older | Treated as newer and moves the marker backwards |
| Same fix reported twice | Detected by equal `fix_time` | Looks like two samples |
| Trail timestamps for the evaluation | Real measurement times, comparable with the phone GPS reference | Need a separate time source |
| Dependence on GNSS time | Needs a valid GNSS date and time | None |

| Aspect | Late samples go to the trail only (chosen) | Late samples are discarded |
| --- | --- | --- |
| Trail completeness after relay delays | Complete | Gaps where relayed copies arrived late |
| Geofence behavior | Unaffected | Unaffected |
| Storage | Same | Slightly less |

### How S6 supports the success metrics

- **Position accuracy (median error at most 5 m):** the marker always shows the newest measured fix, and every trail point carries its GNSS sample time, so the evaluation can match fixes to the 10 marked reference points by time instead of by arrival.
- **Alert latency and alert accuracy:** an `SOS` placed with its last-known fix never drags the marker back to an older position, and geofence alerts are not triggered by late samples.
- **Relay effectiveness:** relayed samples that arrive late still complete the trail, so the analysis sees every delivered position.

## 10. How the decisions meet the success metrics

| Metric | Target | Decisions that contribute | How |
| --- | --- | --- | --- |
| Position accuracy | Median error at most 5 m | S6 | Newest fix by sample time on the map; trail points carry GNSS time for matching against the reference |
| Packet delivery | At least 90% at 300 m | S2, S3 | No extra bytes on air; reordered and relayed copies accepted; exact counting by `(src, counter)` |
| Alert latency | Median under 3 s direct, under 6 s relayed | S2, S3, S4, S5 | No flash wait on the SOS path; crypto under a millisecond; relays do no crypto; retries always re-acknowledged; outsiders cannot forge an ACK to stop retries |
| Man-down performance | At least 90% detected, at most 1 false alert | S1, S3, S5 | One alert per logical event; no injected or replayed alerts |
| Relay effectiveness | At least 90% of packets delivered | S3, S4, S6 | Every retry relayed with its new counter; late relayed copies accepted and placed in order |
| Battery life | At least 12 h | S2, S5 | Hardware AES; about 35 flash writes a day |
| Meshtastic baseline | Delivery and latency side by side | S3 | Delivery is counted once per unique transmission, a clean basis for the side-by-side comparison |

| Proposal behavior | Decision |
| --- | --- |
| Authenticates and decrypts packets, validates senders and message types | S1, S3 (processing order) |
| Tracks counters and duplicate IDs | S2, S3, S5 |
| Invalid or stale replay traffic produces no update | S3 |
| A recognized retry of a recorded urgent event can receive another acknowledgment | S5 |
| Retries keep the logical ID and remain eligible for relay | S2, S4, S5 |
| Effects apply once per logical ID; duplicates are acknowledged | S5 |
| Only a matching acknowledgment from the addressed tracker advances a command | S1, S5 |
| Relays preserve origin and destination | S4 |
| Fresh traffic refreshes last-seen | S3 |
| Older fixes never replace newer ones; a no-fix update keeps the last position | S6 |

## 11. Effect on the radio and firmware plan

Section 9 of the radio and firmware plan listed assumptions owned by this track.

| Assumption in the radio plan | Outcome here |
| --- | --- |
| AES-GCM nonce from `src`, a direction bit, and `counter`, so a 4-byte counter suffices | Confirmed, with the exact layout in S2 (direction, `net_id`, `src`, `dst`, zeros, counter) |
| One key per tracker, shared only with the Pi; relays cannot authenticate | Confirmed in S1 |
| `hop` and `last_hop` unauthenticated; seen cache keyed by `(src, counter)` | Confirmed in S4, with the added per-sender rate limit |
| Counters persist across restarts, for example by reserving blocks in NVS | Confirmed in S2: blocks of 256, refilled in the background |
| `event_id` and `cmd_id` are 16-bit and unique per origin within the Pi's duplicate window | Confirmed in S5, scoped per `key_ver`, with a 10-minute recency rule for urgent retries |
| `fix_time` lets the Pi order delayed samples | Confirmed in S6 |

Two refinements to record in `protocol/spec.md`:

- `dst = 0xFF` is reserved and never used for encrypted traffic, because there is no shared key.
- The tracker needs a custom partition table with the read-only `fl_keys` partition from S1.

No field, size, or airtime figure in the radio plan changes.

## 12. How the decisions will be validated

| Decision | Validation |
| --- | --- |
| S1 | Bench: an unprovisioned tracker stays silent; a disabled device is rejected by ingest; re-provisioning with a new `key_ver` resets counters and IDs on both ends |
| S2 | Test vectors for nonce construction and sealed packets, shared by C and Python tests; host test of counter reservation with a simulated power cut at every step |
| S3 | Window test vectors (sequences of counters with the expected new, duplicate, or stale result); negative packet vectors (changed AAD byte, changed body, changed tag, wrong key, uplink nonce on a downlink packet, unknown `src`); bench test replaying captured frames through the gateway with `tools/fake-tracker`, before and after a Pi restart, with no state change expected |
| S4 | Vector proving that changing `hop` and `last_hop` still decrypts; host tests of every eligibility rule and the rate limit |
| S5 | Host tests of retry recognition, wrap, and the recency rule; bench test with the Pi's `EVENT_ACK` suppressed for a few retries, expecting one alert and one acknowledgment per received copy |
| S6 | pytest cases for every row of the S6 table, including an `SOS` with an older fix and a late relayed `STATUS` |

## 13. Work breakdown

Each step is a separate PR on its own branch, following `.github/pull_request_template.md`.

1. Write decision records `0007` to `0012` in `docs/decisions/`.
2. Add the security section to `protocol/spec.md`: nonce, AAD, processing order, replay window, ID rules, ordering rules.
3. Generate the crypto, replay, and ordering test vectors in `protocol/test-vectors/` with a Python reference encoder, together with the radio plan's packet vectors.
4. Write `deploy/provisioning/README.md` and specify the provisioning tool.
5. Tick the six "Security and ordering" milestones in `docs/plan.md` in the PR that merges the spec.

Steps 1 and 2 can start immediately; step 3 finishes the radio plan's test-vector step, which was waiting on the nonce construction.

## 14. Open questions

None.

Resolved: flash and NVS encryption stay off on every board until Phase 12, so no eFuse is burned during development.
For the field evaluation, the trackers are flashed with a field build that enables them and are then re-provisioned.
