# Firmware

PlatformIO projects for the field hardware.
`tracker/` targets the Heltec Wireless Tracker V1.1 (`heltec_wireless_tracker`), and `gateway/` targets the Heltec WiFi LoRa 32 V4 (`heltec_wifi_lora_32_V4`).
`common/` holds code shared by both boards.
Both `src/main.cpp` files are placeholders until the firmware milestones in `docs/plan.md` replace them.

## Build, run, and test

PlatformIO Core 6.2.0, run through uv so no global install is needed.
Run every command from `firmware/`, replacing `<project>` with `tracker` or `gateway`.
CI builds both projects in the `firmware` job of `.github/workflows/ci.yml`.

| Task | Command |
| --- | --- |
| Install platform and toolchain (first time) | `uvx --from platformio==6.2.0 pio pkg install -d <project>` |
| Build | `uvx --from platformio==6.2.0 pio run -d <project>` |
| Upload to a connected board | `uvx --from platformio==6.2.0 pio run -d <project> -t upload` |
| Serial monitor | `uvx --from platformio==6.2.0 pio device monitor -d <project>` |
| Unit tests | `uvx --from platformio==6.2.0 pio test -d <project>` (no tests yet) |

- Run `pio pkg install` before the first build: it downloads the ESP32 toolchain into `~/.platformio` (a few minutes), and a `pio run` that has to install the toolchain itself fails without an error message.
- The platform is pinned to `platformio/espressif32@8.0.0` in each `platformio.ini`.
- Pin library versions in `platformio.ini` (`lib_deps`) so builds stay reproducible.
