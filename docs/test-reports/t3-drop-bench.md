# T3 padded-drop bench build

The successful physical drop on 8 December 2026 used ESP-IDF v5.5 and the tracker defaults with the [T3 overlay](../../firmware/tracker/sdkconfig.t3-bench). Use a fresh output directory to generate the configuration from those inputs.

```sh
idf.py -C firmware/tracker -B /tmp/fireteam-t3-bench \
  -D SDKCONFIG=/tmp/fireteam-t3-bench/sdkconfig \
  -D 'SDKCONFIG_DEFAULTS=sdkconfig.defaults;sdkconfig.t3-bench' build
```

T3 is a Heltec Wireless Tracker V2 with ESP32-S3 and 8 MB flash. The tested application used DIO flash mode at 80 MHz and the application offset was `0x10000`. The flashed application SHA-256 was `3e14f905ac20a19fedcd2894e534734cc4172b9f79fa630d9b64a75fe7dde680`. This identifies the tested binary. ESP-IDF can embed build metadata, so a fresh build can produce a different hash.

T3 used Vext and common ground for the MPU-6050, GPIO16 for SDA, GPIO15 for SCL, GPIO17 for the normally open SOS button, and GPIO47 for the passive piezo through its series resistor. See the [wiring reference](../hardware/tracker-wiring.md).

The bench detector used a 2.5 g impact threshold, a 2-second orientation window, a 45° orientation threshold, and a 10-second settling allowance at the start of the stillness stage. Motion during the allowance resets the stillness count. The alarm requires 30 seconds of stillness and a 15-second countdown. The bench build also records the orientation vectors. The default firmware uses the specification’s 60° criterion and immediate motion exit from the stillness stage.

T3 recorded a 66.92° orientation change, took 31.120 seconds from entering stillness to countdown, and raised man-down event 1969 after the 15-second countdown. The tracker logged the gateway acknowledgment 401 ms after the alarm. The separate T1 screenshot used USB-injected bench inputs and shows SOS 1121 and simulated man-down 1122.
