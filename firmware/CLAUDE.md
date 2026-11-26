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

## Heltec Wireless Tracker V2 USB bench test

From `firmware/` with ESP-IDF v5.5 active, build the RAM diagnostic and run it on the tracker's USB serial port. The host uses the esptool 4.x and pyserial packages in the ESP-IDF environment.

```sh
idf.py -C examples/tracker_usb_bench build
python ../deploy/bench/check_tracker.py /dev/cu.usbmodem1101 examples/tracker_usb_bench/build/tracker_usb_bench.bin
```

Substitute the actual port shown by `python -m serial.tools.list_ports -v`. The script temporarily runs the diagnostic in RAM. The diagnostic resets the onboard SX1262 and reads its status over SPI once. A USB query retrieves the recorded result. A successful response starts with `tracker-bench ESP_OK` and includes the raw status byte. The script then reboots the tracker into its installed firmware. To recover after physical disconnection, reconnect USB or tap RST.

On the Mac bench, the Rev 2.0 board returned `tracker-bench ESP_OK status=0x2a`. Bits 6–4 were 2 (RC standby). This exercises two-way USB and the onboard SPI command path. An over-the-air link test requires a second radio. [Heltec board schematic](https://resource.heltec.cn/download/Wireless_Tracker_V2/Schematic/HTIT-Tracker-FEM_V2.2.pdf) · [Espressif RAM loader](https://docs.espressif.com/projects/esptool/en/release-v4/esp32s3/esptool/advanced-commands.html)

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
