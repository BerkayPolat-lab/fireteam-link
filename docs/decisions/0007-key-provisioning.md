# 0007: Device identity and key provisioning

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Security and ordering plan, section 4 (S1)](../phase1-security-ordering-plan.md#4-s1-device-identity-and-key-provisioning)
- **Answers:** "per-device key provisioning"

## Context

The adversary has a 915 MHz radio, knows the protocol, and may capture a tracker and read its flash.
Ingest must authenticate senders, and a command acknowledgment must prove that the addressed tracker accepted the command.
Development boards must never burn eFuses, but the Phase 12 field trackers should not give up their key to anyone with a USB cable.

## Decision

- Every device has a 1-byte ID: `0x00` is the command post and `0x01` to `0xFD` are trackers ([spec section 2](../../protocol/spec.md#2-addressing-and-identity)).
- Each tracker has its own random AES-128 key, shared only with the Pi, protecting both directions ([spec 4.1](../../protocol/spec.md#41-keys)).
  There is no team key, so there is no encrypted broadcast and `dst = 0xFF` is never used for encrypted traffic.
- Each provisioning run increments a 16-bit `key_ver`; counters, replay windows, and logical IDs restart with it.
- Keys are generated on the Pi with `secrets.token_bytes(16)`, with the tracker on the Pi's USB, so they never exist on a laptop.
- The tracker receives `net_id`, `dev_id`, `key_ver`, and `aes_key` in a dedicated `fl_keys` NVS partition flagged `readonly`; counters and IDs live in the normal `nvs` partition.
  Every tracker runs the same firmware image, and an unprovisioned tracker shows "Not provisioned" and never transmits.
- The Pi keeps keys in `/etc/fireteam-link/keystore.json` (mode `0600`, owner `fl-ingest`); disabling a device makes ingest reject it and the outbox refuse it.
- The procedure, keystore format, and partition table are in [`deploy/provisioning/README.md`](../../deploy/provisioning/README.md).
- CI fails if key material is committed (`tools/ci/secret_scan.py`) or if a development configuration enables flash encryption, NVS encryption, or secure boot (`tools/ci/check_flash_encryption_off.py`).

### Field build (Phase 12)

Development builds keep flash encryption, NVS encryption, and secure boot off.
`tools/ci/check_flash_encryption_off.py` enforces it: it rejects `CONFIG_SECURE_FLASH_ENC_ENABLED=y`, `CONFIG_NVS_ENCRYPTION=y`, `CONFIG_SECURE_BOOT=y`, and partitions flagged `encrypted` in every `sdkconfig*` file and partition CSV under `firmware/`, except files whose name ends in `.field`.
Phase 12 creates `firmware/tracker/sdkconfig.defaults.field` and builds the field image with `idf.py -B build-field -D SDKCONFIG=sdkconfig.field -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.defaults.field" build`.

```text
# firmware/tracker/sdkconfig.defaults.field (Phase 12)
CONFIG_SECURE_FLASH_ENC_ENABLED=y
CONFIG_SECURE_FLASH_ENCRYPTION_MODE_RELEASE=y
CONFIG_SECURE_ENABLE_SECURE_ROM_DL_MODE=y
CONFIG_NVS_ENCRYPTION=y
CONFIG_NVS_SEC_KEY_PROTECT_USING_HMAC=y
CONFIG_NVS_SEC_HMAC_EFUSE_KEY_ID=1
```

- **Release mode, not development mode.**
  Development mode lets ROM download mode encrypt any plaintext it is sent, so anyone with a cable could flash code that reads the key; Espressif marks it "NOT SECURE".
  Release mode burns `DIS_DOWNLOAD_MANUAL_ENCRYPT`, and secure download mode limits the ROM to basic flash writes, so a captured tracker cannot run attacker-chosen code or read its flash.
- **NVS encryption with the HMAC scheme.**
  `CONFIG_NVS_SEC_KEY_PROTECT_USING_HMAC` derives the NVS XTS keys at runtime from an HMAC key in eFuse `BLOCK_KEY1` (purpose `HMAC_UP`), so no key is stored in flash and no `nvs_keys` partition is needed.
  The flash-encryption scheme (`CONFIG_NVS_SEC_KEY_PROTECT_USING_FLASH_ENC`) was rejected: its `nvs_keys` partition must itself be flash-encrypted, so the Pi would have to pre-encrypt one more partition for every key change.
  Flash encryption stays on as well, because without it a captured board could run code that drives the HMAC peripheral and decrypts NVS.
- **Both NVS partitions are covered.**
  `nvs_flash_init()` initializes the counter and ID `nvs` partition encrypted with the HMAC-derived keys.
  The firmware opens `fl_keys` with `nvs_flash_secure_init_partition()` using the configuration from `nvs_flash_read_security_cfg_v2()`, the same derived keys.
  NVS partitions are never flagged `encrypted` in the partition table; NVS encrypts its own pages, and flash encryption covers the bootloader, partition table, and app.
- **Host-generated keys, retained on the Pi.**
  The provisioning tool generates a 32-byte flash encryption key and a 32-byte HMAC key per field tracker with `secrets.token_bytes(32)` and burns them with `espefuse.py burn_key BLOCK_KEY0 <file> XTS_AES_128_KEY` and `espefuse.py burn_key BLOCK_KEY1 <file> HMAC_UP` while full download mode is still available; `burn_key` read-protects both.
  On first boot the bootloader finds the burned key, encrypts the flash in place, and switches to release mode and secure download mode.
  Both keys are kept in `/etc/fireteam-link/field-keys/` (mode `0700`, owner root), never read by ingest.
- **Re-provisioning after enabling it.**
  Converting a development tracker starts with `esptool.py erase_flash`, because encrypted NVS cannot read plaintext pages, and always issues a new key and `key_ver`, because the development key sat in plaintext flash.
  The `fl_keys` image is built with `nvs_partition_gen.py encrypt ... --keygen --key_protect_hmac --kp_hmac_inputkey <hmac key>`.
  The new `key_ver` makes the tracker reset its counter mark and event IDs to 1, and the Pi resets the replay window, downlink counter, and `cmd_id` for that device.
- **Reflashing an encrypted board.**
  `parttool.py`, `idf.py flash`, `idf.py encrypted-flash`, `espefuse.py`, reading flash, and the esptool stub no longer work, and the board can never return to a development build.
  A new key is written with `esptool.py --no-stub write_flash` at the fixed `fl_keys` offset, since NVS pages are not flash-encrypted.
  New firmware is pre-encrypted with the retained key (`espsecure.py encrypt_flash_data --aes_xts --keyfile <key> --address 0x10000`) and written the same way.
  There is no OTA path, because the tracker has no OTA partitions; losing the retained keys retires the board.
- **Secure boot stays off** in Phase 12: release mode already keeps unsigned attacker code from running without the Pi-held flash key, and secure boot would add a signing key and more irreversible eFuses.

Sources (ESP-IDF v5.5, ESP32-S3): [flash encryption](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/security/flash-encryption.html), [NVS encryption](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/storage/nvs_encryption.html), [NVS partition generator](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/storage/nvs_partition_gen.html), [security enablement workflows](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/security/security-features-enablement-workflows.html), and the [Kconfig reference](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/kconfig-reference.html).

## Alternatives considered

| Aspect | Per-device keys (chosen) | One team-wide key |
| --- | --- | --- |
| A captured tracker exposes | Its own traffic | All traffic, and lets the attacker impersonate anyone |
| Revocation | Disable one device | Re-key every device |
| A command ACK proves the addressed tracker accepted it | Yes | No |
| Relays can verify before forwarding | No | Yes |
| Encrypted broadcast | One copy per recipient | One packet |

| Aspect | Read-only NVS partition (chosen) | Key compiled into the firmware |
| --- | --- | --- |
| Firmware images | One for all trackers | One per tracker |
| Keys in build artifacts and CI | Never | In every build |
| Re-keying | Rewrite one small partition | Rebuild and reflash |

| Aspect | Encryption off until Phase 12 (development) | Flash and NVS encryption on (field trackers) |
| --- | --- | --- |
| Key exposure from a captured tracker | Readable with `esptool` | Protected by eFuse keys |
| Workflow | Unchanged | eFuses burned for good; plain reflashing blocked |
| Risk of bricking development boards | None | Real during bring-up |

## Consequences

- A captured tracker exposes only its own traffic until revoked, and, from Phase 12, not even its key without the Pi.
- The Pi is the trust anchor: it holds every AES key and, for field trackers, the flash and HMAC keys.
- Field trackers can still take new firmware and new keys over USB from the Pi, but never a development build again.

## Departures

- The plan only said the field build "enables flash and NVS encryption"; this record fixes release mode, the HMAC scheme, host-generated keys retained on the Pi, and `esptool.py --no-stub write_flash` instead of `parttool.py` for field trackers.
- The encryption-off check also rejects `CONFIG_SECURE_BOOT=y`, which the plan did not mention, because secure boot burns eFuses too.
- The secret scan covers more than key CSVs: the keystore, `*-keys.bin`, `fireteam.passwd`, `api.toml`, and PEM private keys.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_vectors_use_a_distinct_key_per_device`
- Phase 1: `commandpost/tests/protocol/test_crypto.py::test_packet_sealed_with_one_key_fails_with_another`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_repository_has_no_committed_key_material`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_secret_scan_catches_provisioning_formats`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_secret_scan_ignores_test_only_keys_and_placeholders`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_development_builds_keep_encryption_off`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_encryption_check_fails_on_enabled_options`
- Phase 1: `commandpost/tests/protocol/test_ci_guards.py::test_encryption_check_allows_the_field_build_only`
- CI: the Command post job runs `uv run pytest --cov`, which runs `tools/ci/secret_scan.py` and `tools/ci/check_flash_encryption_off.py` on the repository.
- Phase 10 bench: an unprovisioned tracker stays silent; a disabled device is rejected; re-provisioning with a new `key_ver` resets counters and IDs on both ends.
- Phase 12 bench: on one field tracker, `esptool.py --no-stub get_security_info` shows release mode and secure download mode, flash reads fail, and a re-provisioned key and a pre-encrypted firmware update both work.
