# Tracker provisioning

This procedure gives a tracker its identity and AES-128 key and records the same key on the Pi (decision [0007](../../docs/decisions/0007-key-provisioning.md), security plan S1).
Phase 10 includes a provisioning tool for the development firmware.
Development trackers run with flash and NVS encryption off; the Phase 12 field build changes a few steps, listed in [Field trackers](#field-trackers-phase-12).

## Rules

- Keys are generated on the Pi, with the tracker connected to the Pi over USB, so a key never exists on a laptop.
- Keys come from the operating system's secure random generator: `secrets.token_bytes(16)`.
- The tracker gets its key in the read-only `fl_keys` NVS partition; the firmware can read it but not change it.
- The Pi keeps its copy in `/etc/fireteam-link/keystore.json`, outside the repository.
- Flash image working files are removed when the run ends.
  A private pending key record survives a failed USB write so the same key and version can be retried.
- Nothing in this folder except this README is ever committed.

## Identity data

Every tracker runs the same firmware image; its identity lives only in `fl_keys`, namespace `fl_id`.

| Key | NVS type | Meaning |
| --- | --- | --- |
| `net_id` | `u8` | The team network ID, the same on every device and in ingest's configuration |
| `dev_id` | `u8` | Tracker ID, `1` to `253` (`0` is the command post, `254` and `255` are reserved) |
| `key_ver` | `u16` | Incremented on every provisioning run of this device, starting at `1` |
| `aes_key` | blob, 16 bytes | The device's AES-128 key |
| `relay` | `u8` | `1` to relay other devices' packets, `0` not to; a missing key means `1` ([decision 0040](../../docs/decisions/0040-relay-by-provisioning.md)) |

A tracker whose `fl_keys` partition is missing, incomplete, or holds an out-of-range `dev_id` shows "Not provisioned" and never transmits.

## Battery correction

The same partition holds each tracker's two-point battery correction, in namespace `fl_cal` ([decision 0025](../../docs/decisions/0025-battery-reading.md)).
It is not secret, but it belongs to one board, like the identity data.

| Key | NVS type | Meaning |
| --- | --- | --- |
| `bat_gain_ppm` | `i32` | Gain in parts per million, `500000` to `1500000` |
| `bat_off_mv` | `i32` | Offset in millivolts, `-1000` to `1000` |

Measure it before provisioning:

1. Power the tracker's battery input from a bench supply at about 3.5 V, run `bat` on its bench console, and note `raw_mv` and a multimeter's reading on the battery pads.
2. Repeat at about 4.1 V.
3. Run `bat cal <raw_lo> <meter_lo> <raw_hi> <meter_hi>`; it answers with both values, or refuses points that give an implausible correction.

Without these keys the tracker reports uncorrected readings and `"calibrated":0` in its `bat` records.

## Partition table

The tracker's `firmware/tracker/partitions.csv`, with the partition table at the default offset `0x8000`:

```text
# Name,   Type, SubType,  Offset,   Size,     Flags
nvs,      data, nvs,      0x9000,   0x6000,
phy_init, data, phy,      0xf000,   0x1000,
factory,  app,  factory,  0x10000,  2M,
fl_keys,  data, nvs,      0x210000, 0x3000,   readonly
fl_state, data, nvs,      0x213000, 0x5000,
fl_log,   data, littlefs, 0x220000, 0x5E0000,
```

- `nvs` is ESP-IDF's default partition (Wi-Fi and PHY data); Fireteam Link keeps nothing there.
- `fl_state` holds the counter mark, the event ID mark, and the downlink and command windows, all tied to `key_ver` ([spec 4.3](../../protocol/spec.md#43-counters), [decision 0037](../../docs/decisions/0037-fl-state-partition.md)).
  The firmware never erases it; a tracker that cannot use it shows "State error" and transmits nothing until it is re-provisioned as described below.
- `fl_log` is the LittleFS evaluation log ([decision 0041](../../docs/decisions/0041-littlefs-log.md), [`protocol/tracker-log.md`](../../protocol/tracker-log.md)).
- `fl_keys` holds only the identity data and the battery correction above, and its offset is fixed so that field trackers can be re-keyed without reading the partition table.
- No partition carries the `encrypted` flag; `tools/ci/check_flash_encryption_off.py` rejects it in development files.
- The layout needs at least 4 MB of flash; the V2's ESP32-S3FN8 has 8 MB, set in `firmware/tracker/sdkconfig.defaults`, and Phase 12 confirms the field bootloader still fits below `0x8000`.

## Keystore

`/etc/fireteam-link/keystore.json` is owned by `fl-ingest` with mode `0600`, so only the ingest service can read it.
It is a JSON list with one entry per tracker:

```json
[
  {
    "dev_id": 2,
    "label": "T2",
    "key_ver": 3,
    "aes_key": "<32 hex characters>",
    "enabled": true
  }
]
```

| Field | Meaning |
| --- | --- |
| `dev_id` | Tracker ID, `1` to `253`, unique in the list |
| `label` | Callsign shown on the dashboard, 1 to 16 characters |
| `key_ver` | The version provisioned on the tracker |
| `aes_key` | The 16-byte key as 32 lowercase hex characters |
| `enabled` | `false` revokes the device |

Ingest loads the keystore at startup and syncs `dev_id`, `label`, `key_ver`, and `enabled` into the `devices` table, never the key.
The tool replaces the file atomically: it writes a temporary file in the same folder with mode `0600`, flushes it, and renames it over the old one.

## Provisioning a tracker

Run the tool on the Pi after installing the ESP-IDF 5.5 tooling and connecting the desired tracker over USB.
Read the board MAC with the ESP-IDF Python environment using `python -m esptool --chip esp32s3 --port <tracker-port> read_mac`.
Use the stable USB path for the tracker, separate from the gateway port.

```sh
sudo /opt/fireteam-link/venv/bin/python -m fireteam_link.provisioning provision \
  --dev-id 2 --label T2 --net-id 1 --port /dev/serial/by-id/<tracker> \
  --chip-mac <tracker-mac> --idf-path <esp-idf-directory> --tool-python <idf-python>
sudo chown fl-ingest:fl-db /etc/fireteam-link/keystore.json
sudo systemctl restart fireteam-ingest.service
```

Add `--battery-calibration <gain-ppm> <offset-mv>` if calibrated values were measured.
Use the same arguments to resume any pending write.
The development tool verifies the chip MAC, the partition layout, and the written bytes before replacing the keystore.
The steps below describe the procedure the tool automates.

1. Read the keystore and choose `key_ver`: one more than the device's current value, or `1` for a new device.
2. Generate the key with `secrets.token_bytes(16)`.
3. Create the working folder `deploy/provisioning/keys/` with mode `0700` and write the NVS CSV there with mode `0600`:

   ```text
   key,type,encoding,value
   fl_id,namespace,,
   net_id,data,u8,1
   dev_id,data,u8,2
   key_ver,data,u16,3
   aes_key,data,hex2bin,<32 hex characters>
   relay,data,u8,1
   fl_cal,namespace,,
   bat_gain_ppm,data,i32,<from bat cal>
   bat_off_mv,data,i32,<from bat cal>
   ```

4. Build the partition image:

   ```sh
   python $IDF_PATH/components/nvs_flash/nvs_partition_generator/nvs_partition_gen.py \
       generate deploy/provisioning/keys/tracker-02.csv deploy/provisioning/keys/tracker-02-keys.bin 0x3000
   ```

5. Write it to the tracker's `fl_keys` partition, then read it back and compare:

   ```sh
   python $IDF_PATH/components/partition_table/parttool.py --port /dev/ttyACM0 \
       write_partition --partition-name fl_keys --input deploy/provisioning/keys/tracker-02-keys.bin --ignore-readonly
   python $IDF_PATH/components/partition_table/parttool.py --port /dev/ttyACM0 \
       read_partition --partition-name fl_keys --output deploy/provisioning/keys/tracker-02-check.bin
   ```

6. Add or update the device in the keystore with the same key and `key_ver`, `enabled: true`, and restart the ingest service so it loads the new entry.
7. Delete the CSV, the partition image, and the read-back copy, and remove the working folder.

The tracker is written before the active keystore is replaced.
A partial flash write can make the tracker unavailable until the staged operation is retried.

A tracker showing "State error" has an unusable `fl_state` partition.
Erase it with `python $IDF_PATH/components/partition_table/parttool.py --port /dev/ttyACM0 erase_partition --partition-name fl_state` and then run every step above, so the device comes back with a new key and a new `key_ver`.
Never erase `fl_state` without re-keying: the tracker would restart its counters under a key it has already used, and reuse nonces.
If the keystore update fails after a successful write, rerun the tool with the same arguments; until then the tracker's traffic is rejected as `auth_failed`, which is safe.

## Revoking a tracker

Run `sudo /opt/fireteam-link/venv/bin/python -m fireteam_link.provisioning revoke --dev-id 2` to set `enabled` to `false`.
Then restart `fireteam-ingest.service`.
Ingest then rejects everything from that `src` as `sender_or_direction`, and the outbox refuses to address it.
A revoked device is never re-enabled with its old key; it comes back only through re-provisioning.

## Re-provisioning

Re-provisioning runs the same procedure and always issues a new key with a new `key_ver`.

- On the tracker, the stored `key_ver` no longer matches, so the counter mark and the event ID sequence restart at `1` and the downlink and command windows are cleared ([spec 4.3](../../protocol/spec.md#43-counters)).
- On the Pi, link state, `cmd_id` allocation, and urgent events are keyed by `(dev_id, key_ver)`, so the new version starts with a fresh replay window, downlink counter, and `cmd_id` sequence.
- Deliveries still pending under the old `key_ver` can no longer be acknowledged and end as unconfirmed.
- Any flash erase on a tracker must be followed by re-provisioning, because a counter mark lost under an unchanged key could repeat a nonce.

## Field trackers (Phase 12)

The field build turns on flash encryption in release mode and NVS encryption with the HMAC scheme; [decision 0007](../../docs/decisions/0007-key-provisioning.md#field-build-phase-12) specifies it.
The procedure above changes in these ways:

- Converting a development tracker starts with `esptool.py erase_flash` and always issues a new key and `key_ver`.
- The tool also generates a 32-byte flash encryption key and a 32-byte HMAC key per tracker, burns them with `espefuse.py burn_key` (`XTS_AES_128_KEY` in `BLOCK_KEY0`, `HMAC_UP` in `BLOCK_KEY1`), and keeps them in `/etc/fireteam-link/field-keys/` (owner root, mode `0700`) as `tracker-02-fe-keys.bin` and `tracker-02-hmac-keys.bin`.
- Step 4 uses `nvs_partition_gen.py encrypt ... --keygen --key_protect_hmac --kp_hmac_inputkey <HMAC key file>` instead of `generate`.
- Step 5 uses `esptool.py --no-stub --port /dev/ttyACM0 write_flash 0x210000 <image>` instead of `parttool.py`, because secure download mode allows basic flash writes but no reads, and there is no read-back check.

## Secrets in the repository

`tools/ci/secret_scan.py` fails CI if any of these is committed:

- any file under `deploy/provisioning/keys/`,
- a file named `*-keys.bin`, `*.keystore`, or `keystore.json`,
- `fireteam.passwd` (Mosquitto passwords) or `api.toml` (operator passphrase hash),
- an NVS CSV line `aes_key,data,hex2bin,` followed by 32 hex digits,
- a keystore entry `"aes_key": "` followed by 32 hex digits,
- a PEM private key.

Examples in this repository therefore write `<32 hex characters>` and never a real key; the test vectors use the field name `key_hex` for their test-only keys.
