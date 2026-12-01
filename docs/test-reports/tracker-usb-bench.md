# Mac USB tracker bench measurements

## November 25, 2026

The Heltec Wireless Tracker Rev 2.0 was powered by the Mac over USB. ESP-IDF v5.5 built the RAM diagnostic for its ESP32-S3.
The separate Waveshare expansion board was disconnected.

| Check | Observation | What it establishes |
| --- | --- | --- |
| USB and SX1262 SPI | Mac received `tracker-bench ESP_OK status=0x2a` | The tracker answered a USB query and the onboard radio reported RC standby after reset. |
| GNSS UART | `gnss-bench bytes=12456 active=0 void=12` in a 12-second sample | The onboard UC6580 emitted 12 checksum-valid RMC sentences reporting no fix. |
| Isolated RMC status tests | 8/8 cases passed on the Mac and the Pi 3 B+ | The decoder handles active and void status, corrupt or truncated data, other sentence types, malformed and unknown status fields, and empty input. |
| Pi bench staging | The Mac and Pi binaries had the same SHA-256 digest, `de52b2e79f7c3734f676dbcf21a7732611c2ff3f21b3a6197d71c6113c4d12f5` | The Pi has the tested image and its Python 3.9 runner starts. The Mac hosted the physical USB test. |

Reproduce the measurements with the [firmware bench commands](../../firmware/CLAUDE.md#gnss-bench-sample) and [Pi setup](../../deploy/bench/README.md#remote-checks).

### One-minute indoor acquisition

The operator confirmed that the tracker was indoors for the longer Mac USB test.
The receiver delivered 112,435 UART bytes and 60 checksum-valid RMC reports in 60 seconds.
One report was void and 59 were active.
The first active report arrived 2.390 s after sampling started.
The last report arrived at 59.815 s with a valid position and a speed of 0.01 m/s.
The receiver's startup state was uncontrolled, so this timing describes this sample.
The RAM runner hard-reset the board after the test.

The stationary bench tool decodes the last active observation into signed decimal degrees and meters per second on the host.
A void final report clears the comparison position.
Eight additional host tests passed on the Mac and Pi, including hemisphere signs, knots conversion, malformed coordinates, fix loss, and the 10 m comparison.
Updated RAM image SHA-256: `2c19c49916b2eb8408dd213aa59b1b3dac7cbea8f375580d8c4e1e1e091b89c5`. [Reproduction commands](../../firmware/CLAUDE.md#stationary-gnss-accuracy-check)

Outdoor time to first observed fix and separation from a simultaneously observed phone reference remain unmeasured.
The indoor tests exercised no-fix and valid-fix observations on hardware.
The active-to-void transition has only been exercised with a host fixture.
These runs tested the temporary diagnostic.
The deployable tracker on the bench branch at commit `7151c4b` was a placeholder.
These measurements apply to the standalone RAM diagnostic.

The single-board tests provide no packet-delivery measurements.
The across-room test in the [assignment plan](../plan.md#phase-2-hardware-bring-up) requires a second working radio.
The planned gateway is a Heltec WiFi LoRa 32 V4.
For a bench substitute, the Waveshare module needs a confirmed matching frequency variant, a compatible host such as a Pico with headers, and working peer firmware.

## November 30, 2026

The gateway was connected to a Raspberry Pi 5 Model B running Debian 12.
The Wireless Tracker V2 was connected to the Mac.
The gateway's USB identity was `7C:4F:AD:04:D0:64` and the tracker's was `44:1B:F6:F7:85:A8`.

Both boards returned `tracker-bench ESP_OK status=0x2a` from the shared SPI status diagnostic.
Both passed binary USB echo for payload lengths 0, 1, 31, 64, and 256 bytes.
The 256-byte payload contained every byte value and was received unchanged.
The host checked the echoed length and complete payload on each exchange.
Both boards returned to their installed applications after the RAM diagnostic.

A separate 12-second GNSS sample on the tracker returned `gnss-bench bytes=6192 active=0 void=11`.
This verifies receiver communication with no position fix during this sample.
The two USB transport checks provide no over-the-air delivery measurement.

The binary test exposed extra status requests queued while the host consumed boot logs.
The host now repeats its status request only after a timeout.
Ten host tests passed on both computers, including fragmented binary replies after noisy boot logs and rejection of a corrupted echo.
Complete original flash backups were saved for both boards and verified by size and SHA-256.
The gateway's factory build metadata selected KCT8103L in Heltec's board definitions from that period.
That is evidence for selecting the repository's V4.3 configuration, with the physical RF chip still unverified.
