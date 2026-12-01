# Firmware

ESP-IDF projects in C for the field hardware.
`tracker/` targets the Heltec Wireless Tracker V2, and `gateway/` targets the Heltec WiFi LoRa 32 V4; both boards are ESP32-S3 (`esp32s3`).
`common/` holds portable C shared by both boards and tested on the host; `components/` holds ESP-IDF components shared by both boards (`fl_radio`, `fl_health`).
The tracker runs the Phase 3 tracker firmware ([`docs/phase3-tracker-firmware-plan.md`](../docs/phase3-tracker-firmware-plan.md)): every behavior of spec section 9 lives in the portable core `tracker/core/` ([decision 0032](../docs/decisions/0032-portable-core.md)), and `tracker/main/` holds the ESP-IDF tasks and drivers around it.
The gateway still runs the Phase 2 framed radio modem of spec section 6 ([`docs/phase2-hardware-bringup-plan.md`](../docs/phase2-hardware-bringup-plan.md)).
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
| Host tests: run (from the repository root) | `ctest --test-dir build/host-tests -R '^p[23]_' --output-on-failure` |
| Host tests: Phase 3 only | `ctest --test-dir build/host-tests -R '^p3_' --output-on-failure` |
| Host test coverage (from the repository root; fails below 90% of lines) | `cmake -S firmware/common/test -B build/host-coverage -G Ninja -DFL_COVERAGE=ON -DFL_SANITIZE=OFF && cmake --build build/host-coverage && ctest --test-dir build/host-coverage -R '^p[23]_' && uvx gcovr@8.3 --root . --filter firmware/common/src/ --filter firmware/tracker/core/src/ --fail-under-line 90 --print-summary build/host-coverage` |
| Regenerate `protocol/test-vectors/tracker-log-sample.csv` after changing the log format | `cmake --build build/host-tests --target tracker_log_sample` (from the repository root) |
| Tracker bench image (bench console on) | `idf.py -C tracker -B tracker/build-bench -D SDKCONFIG=build-bench/sdkconfig -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.bench" build`, then add `-p <port> flash monitor` |
| Check the field image has no bench console | `tools/ci/check_field_build.sh` after a field build (from the repository root, with ESP-IDF loaded) |
| Crypto vector app (board side of `crypto_vectors.py`) | `idf.py -C common/test_apps/crypto_vectors -p <port> flash` |
| Regenerate `common/include/fl/constants.h` after changing `protocol/constants.json` | `uv run python -m fireteam_link.protocol.c_header` (from `commandpost/`) |
| Tracker bench console (`fl>` prompt, bench image only) | `idf.py -C tracker -B tracker/build-bench -p <port> monitor`, then `help`; commands are listed in [`tools/bench/README.md`](../tools/bench/README.md) |
| Bench checks | Scripts in [`tools/bench/`](../tools/bench/README.md), for example `uv run --project commandpost python tools/bench/smoke.py --tracker <port> --gateway <port> --operator <name>` |

- The target comes from `CONFIG_IDF_TARGET="esp32s3"` in each project's `sdkconfig.defaults`, so `idf.py set-target` is not needed.
- `sdkconfig.defaults` is the reviewed source of configuration.
  The generated `sdkconfig`, `build/`, and `managed_components/` are git-ignored.
- Pin component versions in `main/idf_component.yml` and commit the `dependencies.lock` file the build generates, so builds stay reproducible.
- `common/` and `components/` are added to both projects through `EXTRA_COMPONENT_DIRS` in their top-level `CMakeLists.txt`; `common/` builds as an ESP-IDF component under `idf.py` and as a static library for the host tests ([decision 0022](../docs/decisions/0022-firmware-structure-and-host-tests.md)).
- Host tests are Unity suites named `p2_*` and `p3_*` in `common/test/` and `tracker/core/test/`, built with AddressSanitizer, UndefinedBehaviorSanitizer, and every warning as an error; CI runs them and the coverage floor in the Firmware host tests job ([decision 0033](../docs/decisions/0033-host-test-toolchain.md)).
  Each case names its requirement and decisions (`FL_TEST(fn, "P3-Rxx", "nnnn")`), and with `FL_TEST_RESULTS_DIR` set the suites write JSON lines results that `tools/test-report/` reads.
  Register every new suite in `common/test/CMakeLists.txt`; `commandpost/tests/firmware/test_host_tests.py` fails if one is missing.
- The tracker core (`tracker/core/`) is plain C with no ESP-IDF header; it reaches the board only through `fl_ports_t`, takes the time as an argument, and hands out packets through `fl_core_next_tx` ([decision 0032](../docs/decisions/0032-portable-core.md)).
  Man-down detector traces live in `tracker/core/test/traces/`; every CSV there is replayed by `p3_man_down_detector`.
- The bench console exists only in the bench image (`CONFIG_FL_BENCH_CONSOLE`, set by `tracker/sdkconfig.bench`); the field image leaves `console.c` out, and CI checks it with `tools/ci/check_field_build.sh` ([decision 0042](../docs/decisions/0042-bench-build-and-gate.md)).
- `protocol/test-vectors/tracker-log-sample.csv` is written by the core on the host; never edit it by hand, and the CTest `p3_log_sample` fails if it is out of date ([decision 0041](../docs/decisions/0041-littlefs-log.md)).
- `common/test_apps/crypto_vectors/` is a small ESP-IDF app that runs the shared AES-GCM code on the board's AES peripheral for `tools/bench/crypto_vectors.py` ([decision 0035](../docs/decisions/0035-aes-gcm-mbedtls.md)); CI builds it next to the two projects.
- `common/include/fl/constants.h` is generated; never edit it by hand, and CI fails if it is out of date.
- Both projects run the FreeRTOS tick at 1,000 Hz, which RadioLib's ESP-IDF HAL requires ([decision 0028](../docs/decisions/0028-radio.md)); keep `CONFIG_FREERTOS_HZ=1000`.
- The gateway's front end depends on the board revision: choose V4.3 (default) or V4.2 under "Fireteam Link gateway" in `idf.py -C gateway menuconfig`, and check the `"revision"` in its boot record.
- The SX1262 output power is `CONFIG_FL_RADIO_CHIP_POWER_DBM` on each board; it is set so the antenna port measures 20 dBm, and the calibrated values are recorded in decision 0028.
- The gateway's USB port carries only frames; its console and boot log are on UART0 (GPIO43 and GPIO44), and its logs reach the Pi as `LOG` frames ([decision 0029](../docs/decisions/0029-gateway-modem.md)).
  Radio dumps use two correlated `radio_part` LOG records to fit the 255-byte payload limit.
  The Python bench link combines them into the same `radio` record returned for tracker dumps.
- The tracker uses the custom partition table `tracker/partitions.csv`: the read-only `fl_keys` partition of decision 0007, the `fl_state` NVS partition for counters and replay windows ([decision 0037](../docs/decisions/0037-fl-state-partition.md)), and the `fl_log` LittleFS partition for the evaluation log ([decision 0041](../docs/decisions/0041-littlefs-log.md)).
- Legacy I2C only on the tracker: `espressif/mpu6050` uses ESP-IDF's legacy I2C driver, which aborts at boot if the new `i2c_master` driver is linked too, so every I2C user in the tracker image must use the legacy driver ([decision 0006](../docs/decisions/0006-tracker-interaction.md)).
  Check every new tracker component against this rule; CI runs `tools/ci/check_tracker_i2c.sh` on the tracker ELF after the build.
- Tracker records use a mutex-protected 1 KiB buffer shared across tasks.
  Records that exceed it produce a complete error record.
  The health task has a 6 KiB stack for sensor snapshots, health formatting, and standard I/O.
  `uv run pytest tests/firmware/test_records.py` from `commandpost/` checks the production formatter's long-record and overflow behavior.
- Flash encryption, NVS encryption, and secure boot stay off on every board until the Phase 12 field build ([decision 0007](../docs/decisions/0007-key-provisioning.md)), because enabling them burns eFuses.
  CI runs `python3 tools/ci/check_flash_encryption_off.py` (from the repository root) on every `sdkconfig*` and partition table; only files ending in `.field` are exempt.

## Heltec Wireless Tracker V2 USB bench test

From `firmware/` with ESP-IDF v5.5 active, build the RAM diagnostic and run it on the tracker's USB serial port. The host uses the esptool 4.x and pyserial packages in the ESP-IDF environment.

```sh
idf.py -C examples/tracker_usb_bench build
python ../deploy/bench/check_tracker.py /dev/cu.usbmodem1101 examples/tracker_usb_bench/build/tracker_usb_bench.bin
```

Substitute the actual port shown by `python -m serial.tools.list_ports -v`. The script temporarily runs the diagnostic in RAM. The diagnostic resets the onboard SX1262 and reads its status over SPI once. A USB query retrieves the recorded result. A successful response starts with `tracker-bench ESP_OK` and includes the raw status byte. The script then reboots the tracker into its installed firmware. To recover after physical disconnection, reconnect USB or tap RST.

On the Mac bench, the Rev 2.0 board returned `tracker-bench ESP_OK status=0x2a`. Bits 6–4 were 2 (RC standby). This exercises two-way USB and the onboard SPI command path. An over-the-air link test requires a second radio. [Heltec board schematic](https://resource.heltec.cn/download/Wireless_Tracker_V2/Schematic/HTIT-Tracker-FEM_V2.2.pdf) · [Espressif RAM loader](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/advanced-commands.html)

### Binary USB check

Add `--usb-echo` to exercise payload lengths 0, 1, 31, 64, and 256 bytes.
The final payload covers every byte value, including the diagnostic's command characters.
The host verifies the returned length and payload exactly.
This option is mutually exclusive with GNSS sampling.

```sh
python ../deploy/bench/check_tracker.py --usb-echo /dev/cu.usbmodem101 examples/tracker_usb_bench/build/tracker_usb_bench.bin
python -m unittest discover -s ../deploy/bench -p 'test_*.py'
```

The same status and echo check has been exercised on the Pi-connected WiFi LoRa 32 V4.
Its SX1262 SPI and reset pins match the tracker header used by this RAM image.
Pass the gateway's absolute `/dev/serial/by-id/...` path and use only the status or USB echo mode on that board.
The tracker-specific GNSS commands use different pins from the gateway.
The example returns to the installed app after each host run.

### GNSS bench sample

Add `--gnss` to the USB bench command to enable the UC6580 power rail (GPIO3) and read its output on GPIO33 (ESP32 UART1 RX, 115200 baud, 8N1). Over 12 seconds the diagnostic counts all received bytes and RMC sentences with valid checksums. `active` counts status A and `void` counts status V. A nonzero void count with zero active reports is a successful receiver communication check with no reported fix. Zero recognized reports fails the check. The runner restores the installed app after sampling.

Run the isolated decoder cases from `firmware/examples/tracker_usb_bench/` after building the example.

```sh
cc -std=c11 -Wall -Wextra -Werror -I main main/nmea_status.c tests/p2_nmea_status.c -o build/p2_nmea_status
./build/p2_nmea_status
```

### Stationary GNSS accuracy check

From `firmware/`, run the following with the tracker stationary. For the outdoor comparison, put a phone beside the tracker, obtain a current decimal-degree reading, and append `--reference LAT LON` using the phone's latitude and longitude. Record the phone's reported uncertainty and whether the receiver had been running before the test.

```sh
python ../deploy/bench/check_tracker.py --acquisition /dev/cu.usbmodem1101 examples/tracker_usb_bench/build/tracker_usb_bench.bin
python -m unittest discover -s ../deploy/bench -p test_gnss_accuracy.py
```

The 60-second observation begins when the bench configures the receiver power and UART. The result gives the time to the first observed active RMC and the time and status of the last recognized RMC. An active final report provides speed in m/s and, with a phone reference, horizontal separation in meters. A final void report clears the position used for comparison. A run with only void reports confirms receiver communication and leaves the 10 m test open. Receiver startup history affects acquisition time. [RMC field definitions](https://help.fieldsystems.trimble.com/mps566/nmea0183-messages-rmc.htm)
