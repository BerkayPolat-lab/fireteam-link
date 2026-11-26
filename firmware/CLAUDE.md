# Firmware

ESP-IDF projects in C for the field hardware.
`tracker/` targets the Heltec Wireless Tracker V2, and `gateway/` targets the Heltec WiFi LoRa 32 V4; both boards are ESP32-S3 (`esp32s3`).
`common/` holds portable C shared by both boards and tested on the host; `components/` holds ESP-IDF components shared by both boards (`fl_radio`, `fl_health`).
Both projects currently run the Phase 2 bring-up firmware ([`docs/phase2-hardware-bringup-plan.md`](../docs/phase2-hardware-bringup-plan.md)): the tracker exposes every peripheral through a bench console, and the gateway is the framed radio modem of spec section 6.
Pins live only in each project's `main/pin_config.h`; [decision 0021](../docs/decisions/0021-pin-assignments.md) explains every pin and how to debug it.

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
| Host tests: configure and build (from the repository root) | `cmake -S firmware/common/test -B build/host-tests -G Ninja && cmake --build build/host-tests` |
| Host tests: run (from the repository root) | `ctest --test-dir build/host-tests -R '^p2_' --output-on-failure` |
| Regenerate `common/include/fl/constants.h` after changing `protocol/constants.json` | `uv run python -m fireteam_link.protocol.c_header` (from `commandpost/`) |
| Tracker bench console (`fl>` prompt) | `idf.py -C tracker -p <port> monitor`, then `help`; commands are listed in [`tools/bench/README.md`](../tools/bench/README.md) |
| Bench checks | Scripts in [`tools/bench/`](../tools/bench/README.md), for example `uv run --project commandpost python tools/bench/smoke.py --tracker <port> --gateway <port> --operator <name>` |

- The target comes from `CONFIG_IDF_TARGET="esp32s3"` in each project's `sdkconfig.defaults`, so `idf.py set-target` is not needed.
- `sdkconfig.defaults` is the reviewed source of configuration.
  The generated `sdkconfig`, `build/`, and `managed_components/` are git-ignored.
- Pin component versions in `main/idf_component.yml` and commit the `dependencies.lock` file the build generates, so builds stay reproducible.
- `common/` and `components/` are added to both projects through `EXTRA_COMPONENT_DIRS` in their top-level `CMakeLists.txt`; `common/` builds as an ESP-IDF component under `idf.py` and as a static library for the host tests ([decision 0022](../docs/decisions/0022-firmware-structure-and-host-tests.md)).
- Host tests are Unity suites named `p2_*` in `common/test/`, built with AddressSanitizer, UndefinedBehaviorSanitizer, and every warning as an error; CI runs them in the Firmware host tests job.
  Each case names its requirement and decisions (`FL_TEST(fn, "P2-Rxx", "nnnn")`), and with `FL_TEST_RESULTS_DIR` set the suites write JSON lines results that `tools/test-report/` reads.
- `common/include/fl/constants.h` is generated; never edit it by hand, and CI fails if it is out of date.
- Both projects run the FreeRTOS tick at 1,000 Hz, which RadioLib's ESP-IDF HAL requires ([decision 0028](../docs/decisions/0028-radio.md)); keep `CONFIG_FREERTOS_HZ=1000`.
- The gateway's front end depends on the board revision: choose V4.3 (default) or V4.2 under "Fireteam Link gateway" in `idf.py -C gateway menuconfig`, and check the `"revision"` in its boot record.
- The SX1262 output power is `CONFIG_FL_RADIO_CHIP_POWER_DBM` on each board; it is set so the antenna port measures 20 dBm, and the calibrated values are recorded in decision 0028.
- The gateway's USB port carries only frames; its console and boot log are on UART0 (GPIO43 and GPIO44), and its logs reach the Pi as `LOG` frames ([decision 0029](../docs/decisions/0029-gateway-modem.md)).
- The tracker uses the custom partition table `tracker/partitions.csv`, which includes the read-only `fl_keys` partition of decision 0007.
- Legacy I2C only on the tracker: `espressif/mpu6050` uses ESP-IDF's legacy I2C driver, which aborts at boot if the new `i2c_master` driver is linked too, so every I2C user in the tracker image must use the legacy driver ([decision 0006](../docs/decisions/0006-tracker-interaction.md)).
  Check every new tracker component against this rule; CI runs `tools/ci/check_tracker_i2c.sh` on the tracker ELF after the build.
- Flash encryption, NVS encryption, and secure boot stay off on every board until the Phase 12 field build ([decision 0007](../docs/decisions/0007-key-provisioning.md)), because enabling them burns eFuses.
  CI runs `python3 tools/ci/check_flash_encryption_off.py` (from the repository root) on every `sdkconfig*` and partition table; only files ending in `.field` are exempt.
