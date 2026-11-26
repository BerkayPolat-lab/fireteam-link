# Firmware

ESP-IDF projects in C for the field hardware.
`tracker/` targets the Heltec Wireless Tracker V2, and `gateway/` targets the Heltec WiFi LoRa 32 V4; both boards are ESP32-S3 (`esp32s3`).
`common/` holds code shared by both boards.
Both `main/main.c` files are placeholders until the firmware milestones in `docs/plan.md` replace them.

## Stack

- ESP-IDF v5.5, written in C, built with `idf.py` (CMake and Ninja).
- FreeRTOS tasks for concurrency; interrupt handlers only set flags, and the work runs in tasks.
- ESP Component Manager for third-party components, declared in `main/idf_component.yml`.
- Logging with `ESP_LOGx` and a per-file `TAG`.

## Build, run, and test

Install ESP-IDF v5.5 once by following the [ESP-IDF Get Started guide](https://docs.espressif.com/projects/esp-idf/en/v5.5/esp32s3/get-started/index.html), for example into `~/esp/esp-idf`.
Load the environment in every new shell with `. ~/esp/esp-idf/export.sh`.
Run every command from `firmware/`, replacing `<project>` with `tracker` or `gateway`, and `<port>` with the board's serial port (for example `/dev/cu.usbmodem1101`).
CI builds both projects in the `firmware` job of `.github/workflows/ci.yml`, inside the `espressif/idf:v5.5` container.

| Task | Command |
| --- | --- |
| Build | `idf.py -C <project> build` |
| Flash to a connected board | `idf.py -C <project> -p <port> flash` |
| Serial monitor (exit with `Ctrl+]`) | `idf.py -C <project> -p <port> monitor` |
| Flash, then monitor | `idf.py -C <project> -p <port> flash monitor` |
| Change configuration | `idf.py -C <project> menuconfig`, then copy the reviewed options into `sdkconfig.defaults` |
| Remove build output | `idf.py -C <project> fullclean` |
| Unit tests | None yet; host-built tests for `common/` are planned in `docs/phase1-radio-firmware-plan.md` |

- The target comes from `CONFIG_IDF_TARGET="esp32s3"` in each project's `sdkconfig.defaults`, so `idf.py set-target` is not needed.
- `sdkconfig.defaults` is the reviewed source of configuration.
  The generated `sdkconfig`, `build/`, and `managed_components/` are git-ignored.
- Pin component versions in `main/idf_component.yml` and commit the `dependencies.lock` file the build generates, so builds stay reproducible.
- `common/` will become an ESP-IDF component that the projects reference by a local path in `idf_component.yml`.
- Legacy I2C only on the tracker: `espressif/mpu6050` uses ESP-IDF's legacy I2C driver, which aborts at boot if the new `i2c_master` driver is linked too, so every I2C user in the tracker image must use the legacy driver ([decision 0006](../docs/decisions/0006-tracker-interaction.md)).
  Check every new tracker component against this rule; CI runs `tools/ci/check_tracker_i2c.sh` on the tracker ELF after the build.
- Flash encryption, NVS encryption, and secure boot stay off on every board until the Phase 12 field build ([decision 0007](../docs/decisions/0007-key-provisioning.md)), because enabling them burns eFuses.
  CI runs `python3 tools/ci/check_flash_encryption_off.py` (from the repository root) on every `sdkconfig*` and partition table; only files ending in `.field` are exempt.
