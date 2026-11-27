# Phase 2 Plan: Hardware Bring-up

This document plans the nine milestones and the gate of Phase 2 in [`plan.md`](plan.md#phase-2-hardware-bring-up).
Phase 1 fixed the wire contract, the radio profile, and the tracker behavior ([`protocol/spec.md`](../protocol/spec.md) and [decisions 0001 to 0020](decisions/README.md)).
Phase 2 proves that every piece of hardware behind those contracts works on the bench, that the team's LiPo pack can power a tracker for a full mission, and that the gateway carries frames between the radio and the Pi.
The drivers written here are the ones Phase 3 builds on, so they go straight into the final firmware structure rather than into throwaway sketches.

For each decision this plan states the decision, its source, why it was made, and how it serves the project's targets and metrics.
The work breakdown and the tests follow the decisions.
Each decision becomes a record in [`decisions/`](decisions/), numbered from 0021, so the Phase 3 records planned in `phase3-tracker-firmware-plan.md` (pull request #3) are renumbered to follow these.

## Contents

1. [Targets and metrics](#1-targets-and-metrics)
2. [Decisions](#2-decisions)
3. [Work breakdown](#3-work-breakdown)
4. [Tests](#4-tests)

## 1. Targets and metrics

| Target | Metric | Source |
| --- | --- | --- |
| Battery life | At least 12 h on the team's 3.7 V LiPo pack at normal update rates | Proposal section 05; [`plan.md` Phase 2](plan.md#phase-2-hardware-bring-up) |
| Position accuracy | Median error of 5 m or less in the field; within 10 m of a phone reference on the bench | Proposal section 05; Phase 2 GNSS milestone |
| Packet delivery | At least 90% at 300 m line of sight; at least 99% across a room on the bench | Proposal section 05; Phase 2 radio milestone |
| Alert latency | Median SOS-to-dashboard under 3 s direct and under 6 s relayed | Proposal section 05; [decision 0005](decisions/0005-retry-timing.md) |
| Man-down detection | At least 90% of falls detected with at most 1 false alert in 40 activities, which needs faithful acceleration and rotation data | Proposal section 05; [decision 0006](decisions/0006-tracker-interaction.md) |
| Radio conformance | The radio runs exactly profile FL1, with 20 dBm at the antenna port | [Decision 0004](decisions/0004-lora-settings.md); [spec section 7](../protocol/spec.md#7-radio-profile-fl1) |
| Stability | 30 minutes of all peripherals at once with no reset, no watchdog trigger, no bus error, and stable free heap | Phase 2 gate |
| Reproducibility | A teammate builds a working tracker from the wiring document alone | Phase 2 wiring milestone |

## 2. Decisions

| Number | Decision | Milestones it serves |
| --- | --- | --- |
| [B1](#b1-pins-from-the-schematic-of-the-exact-board-revision) | Pins from the schematic of the exact board revision | Wiring, every peripheral |
| [B2](#b2-bring-up-code-in-the-final-firmware-structure) | Bring-up code in the final firmware structure | All |
| [B3](#b3-gnss-over-uart-with-a-portable-nmea-parser) | GNSS over UART with a portable NMEA parser | GNSS |
| [B4](#b4-mpu-6050-ranges-filter-and-bounded-reads) | MPU-6050 ranges, filter, and bounded reads | IMU |
| [B5](#b5-battery-voltage-from-a-calibrated-gated-divider) | Battery voltage from a calibrated, gated divider | Battery level |
| [B6](#b6-lipo-pack-acceptance-and-runtime-measurement) | LiPo pack acceptance and runtime measurement | LiPo pack, battery life |
| [B7](#b7-buttons-on-polled-debounce-logic-and-a-passive-buzzer-on-ledc) | Buttons on polled debounce logic and a passive buzzer on LEDC | Inputs and buzzer |
| [B8](#b8-radio-through-radiolib-with-explicit-front-end-control) | Radio through RadioLib with explicit front-end control | Point-to-point radio |
| [B9](#b9-gateway-as-a-framed-modem-on-native-usb) | Gateway as a framed modem on native USB | Gateway forwarding |
| [B10](#b10-health-telemetry-and-watchdogs) | Health telemetry and watchdogs | Gate, smoke test |
| [B11](#b11-bench-scripts-with-recorded-results) | Bench scripts with recorded results | All bench checks, gate report |

### B1: Pins from the schematic of the exact board revision

#### B1 decision

- Before any wiring, the team records the exact hardware revision of every board: the Wireless Tracker V2 revision printed on the board, and the WiFi LoRa 32 V4 revision (V4.2 or V4.3) and module variant.
- Every value in `pin_config.h` for both boards comes from Heltec's schematic and pin map for that revision, and each one is cited in the wiring document.
- The external parts on the tracker (the MPU-6050, the guarded SOS button, and the buzzer) use header pins that the schematic leaves free and that are not strapping pins.
  On the published V2 pin maps the candidates are GPIO6, GPIO15, GPIO16, GPIO17, and GPIO37, to be confirmed against the schematic.
- The wiring document, `docs/hardware/tracker-wiring.md`, holds:
  - the parts list;
  - a pin table mapping each part pin to its board pin and breadboard hole, matching `pin_config.h` entry for entry;
  - a breadboard diagram;
  - the board revisions it applies to.

#### B1 source

- [Heltec Wireless Tracker V2 product page](https://heltec.org/project/wireless-tracker-v2) and the third-party [espboards V2 pinout](https://www.espboards.dev/esp32/heltec-wireless-tracker-v2/), which disagree on GPIO46 and on which header pins are free.
- [Heltec WiFi LoRa 32 V4 wiki](https://wiki.heltec.org/docs/devices/open-source-hardware/esp32-series/lora-32/wifi-lora-32-v4/): V4.2 uses a GC1109 front end and V4.3 a KCT8103L, and the R8 variant has a different pin map.
- `plan.md` Phase 2 milestone: "review confirms every pin in the document matches the firmware pin configuration, and a teammate who did not do the original wiring builds a working tracker from the document alone."

#### B1 why

- Public pin maps for these boards conflict, and neither product page lists the SX1262 pins, so only the schematic of the board on the desk is a trustworthy source.
- Strapping pins change how the ESP32-S3 boots, so a button or sensor on one could stop a tracker from starting in the field.
- One document that matches the firmware entry for entry is what lets a teammate rebuild a tracker without the original builder.

#### B1 how it meets the targets

- Reproducibility: the wiring milestone's review and rebuild test have a single source to check against.
- Stability: no external part can hold a strapping pin at boot or collide with an on-board function.

### B2: Bring-up code in the final firmware structure

#### B2 decision

- Phase 2 code follows the structure in [the radio and firmware plan](phase1-radio-firmware-plan.md#3-firmware-structure-and-d0-how-the-protocol-is-shared) and [decision 0001](decisions/0001-protocol-definition.md):
  - logic that can run without hardware goes into `firmware/common/` as plain C11: the NMEA parser, IMU unit conversion, the battery mapping, button debounce, and serial framing;
  - drivers go into `firmware/tracker/main/` and `firmware/gateway/main/`.
- Phase 2 sets up the host test toolchain that Phase 3 extends:
  - CMake and CTest with Unity, sanitizers, and per-case JSON results;
  - a Firmware host tests CI job that runs every `p2_` suite.
- Each board's bring-up firmware is the real application with a bench console over USB, which runs one peripheral test or all of them at once.

#### B2 source

- `plan.md`, "Isolating tests by phase": "Firmware test suites are named with a phase prefix (`p2_`, `p3_`, ...) ... and logic is compiled for the host so it runs without a board."
- `plan.md` Phase 2 isolated tests: "Firmware host tests with the `p2_` prefix: NMEA parser, IMU conversion, battery mapping, debounce, and framer."
- `phase3-tracker-firmware-plan.md` (pull request #3) decisions T1, T2, and T11, which this plan's toolchain and console serve.

#### B2 why

- Host-testable parsers and converters let the Phase 2 host tests run in CI on every pull request without boards.
- Writing the drivers once in their final place means Phase 3 starts from code that has already passed the bench.

#### B2 how it meets the targets

- Stability and every later target: the drivers the field system relies on are tested on the host and on the bench before any protocol code uses them.

### B3: GNSS over UART with a portable NMEA parser

#### B3 decision

- The UC6580 is powered through the board's switched `Vext` rail and reset through its reset pin, both under firmware control, and read over UART at the baud rate it starts with.
  The bring-up records that rate and the sentences the receiver sends by default.
- The firmware uses `RMC` and `GGA` at 1 Hz from the receiver's default output and sends it no configuration in Phase 2, so the bench records the true default ([decision 0023](decisions/0023-gnss.md)).
  `RMC` gives validity, UTC date and time, position, and speed; `GGA` gives fix quality, satellites, and HDOP.
- The parser in `firmware/common/`:
  - checks the checksum of every sentence and rejects truncated sentences;
  - ignores unknown sentence types;
  - keeps coordinates as integer `lat_e7` and `lon_e7` and speed in cm/s without floating point.
- A fix is valid only when `RMC` reports status `A`, `GGA` reports a non-zero fix quality, and both carry a valid UTC date and time.
  This is the [spec section 3.3](../protocol/spec.md#33-bodies) rule for `FIX_VALID` and `fix_time`.
- When there is no valid fix, the driver reports no fix instead of the last position.
- The bound for time to first fix is twice the median of five cold starts under open sky on the bench, recorded in the decision record, and never more than 120 s.

#### B3 source

- Proposal sections 03 and 04: UC6580 GNSS and an NMEA parser in the firmware stack.
- `plan.md` Phase 2 milestone: host tests for a valid fix, no fix, a checksum failure, a truncated sentence, and unknown sentence types; a fix "within the time recorded in the decision"; within 10 m of a phone reference outdoors; no stale position indoors.
- [Decision 0012](decisions/0012-sample-ordering.md): the tracker sets `FIX_VALID` and `fix_time` only when the GNSS reports both a valid fix and a valid date and time.
- [espboards V2 pinout](https://www.espboards.dev/esp32/heltec-wireless-tracker-v2/): GNSS UART, reset, PPS, and the `Vext` control pin.

#### B3 why

- `RMC` and `GGA` together carry every field `STATUS` needs, and nothing else is required at 1 Hz.
- Integer coordinates go straight into the wire format with no rounding.
- Reporting no fix instead of a stale one is what lets the Pi show the true state of a teammate indoors.
- A bound measured on the actual receiver is meaningful; an arbitrary number is not.

#### B3 how it meets the targets

- Position accuracy: positions reach the packet at the receiver's full precision, and the bench check against a phone reference catches wiring or parsing errors early.
- Alert latency: an SOS carries the last valid fix without waiting for a new one.
- Battery life: one update per second with two sentence types keeps UART and parsing load minimal.

### B4: MPU-6050 ranges, filter, and bounded reads

#### B4 decision

- The MPU-6050 is driven by `espressif/mpu6050` on the legacy I2C driver, as [decision 0006](decisions/0006-tracker-interaction.md) requires, at 400 kHz on the pins chosen in B1.
- Ranges and filter:
  - accelerometer at ±8 g;
  - gyroscope at ±500 degrees per second;
  - on-chip low-pass filter at about 21 Hz, below the 25 Hz Nyquist limit of the 50 Hz read rate.
- Conversion to integer milli-g and milli-degrees per second lives in `firmware/common/`, so the man-down detector and the Phase 11 analysis receive identical values.
- Every read is bounded in time.
  A failed or missing sensor returns an error to the caller within one read period and never blocks the IMU task, and 25 failed reads raise `IMU_FAULT`.

#### B4 source

- [Decision 0006](decisions/0006-tracker-interaction.md) and [spec section 9.4](../protocol/spec.md#94-man-down-detector): 50 Hz, impact of at least 2.5 g, stillness below 0.05 g and 10 degrees per second.
- The radio and firmware plan, section 8: the legacy I2C rule and the CI symbol check.
- `plan.md` Phase 2 milestone: 1 g within 0.1 g at rest, near-zero rotation, correct axis and sign after 90-degree turns, and an error instead of a hang when the sensor is disconnected.

#### B4 why

- ±8 g keeps a hard fall's impact peak on scale while still resolving the 0.05 g stillness threshold many times over.
- ±500 degrees per second covers a body tipping over without clipping and still resolves 10 degrees per second.
- The filter removes vibration above what 50 Hz sampling can represent.
- Bounded reads keep a loose wire from freezing the task that also watches for falls.

#### B4 how it meets the targets

- Man-down detection: the detector and the Phase 11 data set see unclipped, unaliased motion, which is what tuning toward 90% detection with few false alerts needs.
- Stability: a sensor fault degrades only man-down detection and is reported, while SOS and status keep working.

### B5: Battery voltage from a calibrated, gated divider

#### B5 decision

- The battery is read on the board's battery sense pin through its divider.
  The divider is switched on by its control pin only for the measurement, so it draws no current between readings.
- Readings use ESP-IDF's one-shot ADC driver with its curve-fitting calibration, averaged over 16 samples every 10 s.
- Each tracker gets a two-point linear correction (gain and offset), measured with a multimeter at the bench and written at provisioning into the read-only `fl_keys` partition next to the device's other per-board data.
- The voltage-to-percentage mapping is a piecewise-linear table, measured from the team's pack under the field load during the battery-life test, and kept in `firmware/common` and [decision 0025](decisions/0025-battery-reading.md), because `STATUS` carries millivolts and only the tracker converts.
- `LOW_BATTERY` is set below the voltage at which 15% of the measured runtime remains.

#### B5 source

- `plan.md` Phase 2 milestone: readings within 0.05 V of a multimeter at three supply voltages and on the LiPo pack, and host tests of the mapping at its edges.
- [espboards V2 pinout](https://www.espboards.dev/esp32/heltec-wireless-tracker-v2/): battery sense on GPIO1 with a control pin on GPIO2 and a nominal ratio of 4.9.
- ESP-IDF v5.5 [ADC calibration driver](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/peripherals/adc_calibration.html).
- [Decision 0007](decisions/0007-key-provisioning.md): per-device data lives in `fl_keys`, so every tracker runs the same image.

#### B5 why

- The ADC's own calibration and the nominal divider ratio together leave errors larger than 0.05 V, and a per-board two-point correction removes them.
- A mapping measured on the real pack under the real load is the only honest source for a percentage and for the low-battery warning.

#### B5 how it meets the targets

- Battery life: the operator sees an accurate charge level and is warned while enough runtime remains to swap or recharge.
- Stability: gating the divider removes a constant drain from the battery budget.

### B6: LiPo pack acceptance and runtime measurement

#### B6 decision

- Before the first connection, a multimeter checks the pack's polarity against the board's markings, and the plug is checked against the tracker's 1.25 mm two-pin connector.
  If the plug differs, a short adapter is made with the polarity verified again.
- The first charge runs on the bench under supervision, with charge current measured by a USB power meter and the pack's temperature checked by hand.
  The pack must not exceed its rated charge current.
- Runtime is measured on two trackers from full charge until they stop, under the field load:
  - GNSS on;
  - continuous LoRa receive;
  - a 45-byte packet every 10 s;
  - the display waking as in decision 0006, which in Phase 2 is the backlight on for 30 s every 10 minutes, since the display driver arrives in Phase 3.
  The result is the last logged packet.
- Average current under the same load is measured on the battery lead with a power profiler in ammeter mode for 10 minutes, so runtime can be re-estimated when later firmware changes the load.
- If either battery milestone fails, the team opens a PR that updates the proposal's battery hardware and the battery-life metric before Phase 3 starts, as the Phase 2 gate requires.

#### B6 source

- `plan.md` Phase 2: the pack is "an assumption, so this phase tests it before any tracker firmware is built on it", the connector and polarity check, charging from USB, the 12 h runtime test on two trackers, and the average current measurement.
- [Heltec Wireless Tracker V2 product page](https://heltec.org/project/wireless-tracker-v2): 1.25 mm two-pin lithium battery connector and on-board charging.
- The JLJLUP pack listing linked from `plan.md`.

#### B6 why

- A reversed or mismatched connector can destroy a board or a cell, so it is checked before anything is plugged in.
- Measuring the charge current guards against a charger that exceeds what the pack is rated for.
- Measuring average current turns one long runtime test into a model that later phases can reuse without repeating it.

#### B6 how it meets the targets

- Battery life: the 12 h target is tested on the real pack and the real load before any firmware depends on it, and a failure changes the plan instead of surfacing in the field.

### B7: Buttons on polled debounce logic and a passive buzzer on LEDC

#### B7 decision

- The guarded SOS button goes on a free pin from B1, and the onboard user button on its fixed pin; both use internal pull-ups.
- Interrupts only set flags.
  An input task polls every 10 ms, confirms a press after 20 ms, reports a hold as soon as 1,500 ms (SOS) or 3,000 ms (user button) is reached while still pressed, and waits for release plus 20 ms.
  These are the values in [spec section 9.1](../protocol/spec.md#91-inputs).
- The debounce logic is a pure function of sampled levels and time, in `firmware/common/`, so host tests feed it synthetic edge sequences.
- The user button is a strapping pin on the ESP32-S3, so the wiring document notes that holding it while powering on enters download mode.
- A passive piezo buzzer is driven by an LEDC PWM channel at its resonant frequency, through a transistor if its current exceeds what a GPIO may supply.
- Patterns are defined in one table, each with a distinct rhythm:
  - SOS confirmation: one long tone;
  - message received: two short chirps;
  - man-down countdown: a continuous rising pattern;
  - error: three low tones.

#### B7 source

- [Decision 0006](decisions/0006-tracker-interaction.md) and [spec section 9.1](../protocol/spec.md#91-inputs).
- `plan.md` Phase 2 milestone: host tests with bounce, long press, and both buttons together; 20 presses register exactly 20 events; each buzzer pattern audible and distinct.
- [espboards V2 pinout](https://www.espboards.dev/esp32/heltec-wireless-tracker-v2/): user button on GPIO0, a strapping pin.
- ESP-IDF v5.5 [LEDC driver](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/peripherals/ledc.html).

#### B7 why

- Polling after an interrupt flag gives exact, testable timing, and reporting a hold while it is still pressed is what makes the SOS feel immediate.
- A passive buzzer on PWM can play distinct patterns, which the wearer must be able to tell apart without looking.

#### B7 how it meets the targets

- Alert latency: the SOS hold is reported at 1,500 ms plus at most one poll period and one debounce delay.
- Man-down detection: the wearer can always tell the countdown from other sounds, so cancels are deliberate and false alerts are stopped.

### B8: Radio through RadioLib with explicit front-end control

#### B8 decision

- Both boards drive the SX1262 through RadioLib, pinned, with its ESP-IDF HAL, configured for FL1 from `constants.json`.
- The FreeRTOS tick runs at 1,000 Hz, which RadioLib's ESP-IDF HAL requires, rather than relaxing that check.
- The TCXO voltage, the use of DIO2 as the RF switch, and the front-end control pins (enable, transmit select, and front-end power) are set from the schematic of each board revision in B1.
  The gateway handles the V4.2 and V4.3 front ends separately.
- Calibrating the output power:
  - the SX1262 output is set so the conducted power at the antenna port is 20 dBm, taking the front end's gain into account;
  - this is checked through a fixed attenuator with an RF power meter, or a calibrated SDR if no meter is available;
  - the resulting register setting per board revision is recorded in the decision record.
- A configuration dump reads the radio's settings back after start-up and compares them with `constants.json`.
- The point-to-point check sends 100 packets each way across a room and logs RSSI and SNR.

#### B8 source

- [Decision 0004](decisions/0004-lora-settings.md) and [spec section 7](../protocol/spec.md#7-radio-profile-fl1): FL1, and 20 dBm at the antenna port, with the SX1262 setting lower by the front end's gain, measured in Phase 2.
- The radio and firmware plan, section 3: RadioLib's ESP-IDF HAL needs a 1,000 Hz tick unless `RADIOLIB_RELAX_RTOS_TICK` is defined.
- [Heltec V2 product page](https://heltec.org/project/wireless-tracker-v2) and [V4 wiki](https://wiki.heltec.org/docs/devices/open-source-hardware/esp32-series/lora-32/wifi-lora-32-v4/): both boards have a power amplifier rated to about 28 dBm, and the V4 front end differs by revision.
- [RadioLib discussion on the V4 front end](https://github.com/jgromes/RadioLib/discussions/1665): a stable link was reported once the front-end enable line was managed explicitly.
- `plan.md` Phase 2 milestone: 99% or better across a room each way, RSSI and SNR logged, and a configuration dump that matches the decided settings.

#### B8 why

- With an amplifier of about 28 dBm on both boards, the SX1262's own power setting is not the antenna power.
  Without calibration the trackers could exceed the decided 20 dBm, or fall far short of it.
- Front-end pins that are wrong or left floating are a known cause of links where transmission reports success but nothing is received.
- A full-rate tick keeps RadioLib's timing exact.

#### B8 how it meets the targets

- Radio conformance: every board transmits FL1 at the decided power, proven by the dump and the measurement.
- Packet delivery and relay effectiveness: the link budget in decision 0004 assumes 20 dBm at the antenna, and calibration makes that true on every board.
- Battery life: no board wastes energy transmitting above the decided power.

### B9: Gateway as a framed modem on native USB

#### B9 decision

- The gateway uses the ESP32-S3's native USB Serial/JTAG port as its binary link to the Pi.
- The ESP-IDF console is moved off that port, so only frames from [spec section 6](../protocol/spec.md#6-serial-framing) travel on it, and all diagnostics go out as `LOG` frames through a log hook.
- The framer is the shared C implementation in `firmware/common/`, tested against every Phase 1 framing vector.
- Bring-up implements the full frame set: `RADIO_RX`, `RADIO_TX`, `TX_RESULT`, `HELLO`, `HELLO_REQ`, `HEARTBEAT`, and `LOG`.
- When USB is unplugged, the gateway keeps receiving, drops frames it cannot send, and counts them in `HEARTBEAT`.
  These are counted in `HEARTBEAT` `serial_errors`, the layout's one serial error counter.
  When USB is plugged back in, it sends `HELLO` and resumes without a reset.
- The over-the-air loopback check uses a tracker running a bench echo mode, which sends every packet it receives straight back.

#### B9 source

- [Decision 0003](decisions/0003-serial-framing.md) and [spec section 6](../protocol/spec.md#6-serial-framing).
- [Heltec V4 wiki](https://wiki.heltec.org/docs/devices/open-source-hardware/esp32-series/lora-32/wifi-lora-32-v4/): the V4 removed the CP2102 bridge and uses native USB.
- ESP-IDF v5.5 [USB Serial/JTAG controller console documentation](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-guides/usb-serial-jtag-console.html).
- `plan.md` Phase 2 milestone: the framer passes the Phase 1 vectors on the host; a Pi script sends 1,000 frames including maximum-length frames and receives every one back over the air; unplugging and replugging USB resumes forwarding without a reset.

#### B9 why

- The V4 has no bridge chip, so native USB is the link.
  Keeping console text off it is what keeps the binary stream parseable.
- An echoing tracker closes the loop over the real radio, so one Pi script can check both directions and every frame length.

#### B9 how it meets the targets

- Alert latency: frames reach the Pi as soon as the radio delivers them, with no text parsing in the way.
- Packet delivery: no frame is lost or corrupted between the gateway and the Pi, and a USB reconnect does not interrupt the radio.
- Stability: a cable pulled at the command post never forces a gateway restart.

### B10: Health telemetry and watchdogs

#### B10 decision

- Both boards keep the task watchdog enabled on every long-running task and log the reset reason at every boot.
- Every 10 s each board emits one health record containing:
  - uptime;
  - free heap and its lowest point;
  - each task's lowest free stack;
  - error counters for I2C, SPI, UART, and the radio;
  - the GNSS fix state;
  - the battery voltage.
- The tracker writes the record to its console and the gateway sends it inside `LOG` frames.

#### B10 source

- `plan.md` Phase 2 gate: 30 minutes "with no resets, no watchdog triggers, no bus errors, and stable free heap", and a 5 minute bench smoke test that later gates reuse.
- ESP-IDF v5.5 [watchdog documentation](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/system/wdts.html) and [reset reason API](https://docs.espressif.com/projects/esp-idf/en/release-v5.5/esp32s3/api-reference/system/misc_system_api.html).

#### B10 why

- Each gate criterion becomes a number the bench script reads, instead of something a person watches for.
- The same record serves the smoke test that every later gate reruns.

#### B10 how it meets the targets

- Stability: resets, stalls, bus errors, and leaks are detected and attributed during the 30 minute run.
- Every later target: regressions in firmware load are caught by the smoke test before they reach the field.

### B11: Bench scripts with recorded results

#### B11 decision

- Bench checks are Python scripts in `tools/bench/`, run from the command-post environment, that drive the boards through their bench consoles and the gateway's frames.
- Each script writes a JSON result file with:
  - the raw measurements;
  - the board revisions and firmware commit;
  - the pass criterion and the verdict.
- Result files are committed under `docs/test-reports/bench/phase-2/`.
- `docs/test-reports/requirements/phase-2.toml` links each requirement to its host tests and its bench result.
  `tools/test-report/run.sh 2` re-checks every recorded verdict against its raw data and writes `docs/test-reports/phase-2.md`.
- The bench smoke test, `tools/bench/smoke.py`, is the 5 minute version of the gate run, with the same health criteria.

#### B11 source

- `plan.md` testing strategy: bench procedures in the component `CLAUDE.md` files and scripts in `tools/bench/`.
- `plan.md` Phase 2 isolated tests: bench checks "are run separately with the scripts in `tools/bench/` and recorded in the gate report".
- The Phase 1 test report tool ([`tools/test-report/README.md`](../tools/test-report/README.md)).

#### B11 why

- A scripted, recorded bench run can be repeated by a teammate and audited later, which a handwritten note cannot.
- Re-checking verdicts from raw data stops a mistyped pass from reaching the gate report.

#### B11 how it meets the targets

- Reproducibility: every Phase 2 claim in the gate report points to raw data and to the script that produced it.
- Stability and every later target: the smoke test gives Phases 3 to 13 one command to confirm the hardware still behaves.

## 3. Work breakdown

Requirement IDs `P2-R01` to `P2-R09` follow the order of the milestones in `plan.md`, and the gate items are `P2-G1` to `P2-G6`.

| Step | Work | Requirement | Decisions | Depends on |
| --- | --- | --- | --- | --- |
| 1 | Record board revisions, read the schematics, choose free pins, and draft the wiring document and both `pin_config.h` files | P2-R09 | B1 | None |
| 2 | Host test toolchain, Firmware host tests CI job, `phase-2.toml`, and C results in the test report | All | B2, B11 | None |
| 3 | LiPo pack polarity and connector check, adapter if needed, supervised first charge, boot and transmit on battery | P2-R03 | B6 | 1 |
| 4 | Portable C: NMEA parser, IMU conversion, battery mapping, debounce, and framer, with `p2_` host tests | P2-R01, P2-R02, P2-R04, P2-R06, P2-R08 | B2, B3, B4, B5, B7, B9 | 2 |
| 5 | Tracker drivers: `Vext` and GNSS, MPU-6050, battery ADC with calibration, buttons, buzzer patterns | P2-R01, P2-R02, P2-R04, P2-R06 | B3, B4, B5, B7 | 1, 4 |
| 6 | Radio on both boards: RadioLib, FL1, front-end control per revision, 1,000 Hz tick, configuration dump, power calibration | P2-R07 | B8 | 1 |
| 7 | Gateway modem on native USB: frames, `LOG` hook, `HELLO` on reconnect, `HEARTBEAT` counters; tracker echo mode | P2-R08 | B9 | 4, 6 |
| 8 | Health records and watchdog settings on both boards; bench consoles | Gate | B10, B2 | 5, 6 |
| 9 | Bench scripts for each milestone and the smoke test, writing JSON results | All | B11 | 5, 6, 7, 8 |
| 10 | Bench runs: GNSS outdoors and indoors, IMU orientation, battery at three voltages, 20 presses, buzzer patterns, 100 packets each way, 1,000 frames, USB replug | P2-R01, P2-R02, P2-R04, P2-R06, P2-R07, P2-R08 | All | 9 |
| 11 | Battery-life runs on two trackers and the current measurement; record the mapping table and `LOW_BATTERY` threshold in decision 0025 and `firmware/common` | P2-R05 | B5, B6 | 3, 5, 6 |
| 12 | Teammate rebuild from the wiring document alone; correct the document and pins until it works | P2-R09 | B1 | 1, 5 |
| 13 | 30 minute full-phase run, decision records from 0021, component `CLAUDE.md` updates, and the Phase 2 report | Gate | All | 10, 11, 12 |

Steps 3 to 7 can run in parallel once the pins are chosen, and the long battery runs in step 11 can overlap with steps 8 to 10.

## 4. Tests

Host tests are Unity suites named `p2_*` that run in CI.
Bench checks run with the scripts in `tools/bench/`, and their JSON results are committed and re-checked by the report.

| Requirement | Host tests | Bench checks |
| --- | --- | --- |
| P2-R01 GNSS | `p2_nmea`: recorded sentences for a valid fix, no fix (`RMC` status `V`), a checksum failure, a truncated sentence, unknown sentence types, a valid position with an invalid date, southern and western hemispheres, and speed conversion to cm/s; `FIX_VALID` is set only with a valid fix and a valid date and time | Outdoors: five cold starts, each reaching a fix within the recorded bound, and a position within 10 m of a phone reference; indoors: the tracker reports no fix rather than a stale position |
| P2-R02 IMU | `p2_imu_convert`: raw-to-unit conversion at ±8 g and ±500 degrees per second, at zero, full scale, and negative full scale | At rest the acceleration magnitude is 1 g within 0.1 g and rotation is near zero; a 90-degree turn on each axis moves gravity to the expected axis with the expected sign; a disconnected sensor reports an error within one read period and raises `IMU_FAULT` after 25 reads |
| P2-R03 LiPo pack | None | Polarity and connector recorded before the first connection; charge current within the pack's rating; full charge from the tracker's USB port; the tracker boots and transmits a LoRa packet on battery alone |
| P2-R04 Battery level | `p2_battery`: the voltage-to-percentage mapping at and beyond both ends of the table and between points; the per-board correction | Readings within 0.05 V of a multimeter at three supply voltages and on the LiPo pack |
| P2-R05 Battery life | None | Two trackers under the field load from full charge, each lasting at least 12 h by the last logged packet; the average current under the same load recorded |
| P2-R06 Inputs and buzzer | `p2_debounce`: bounce on press and release, a short press, a 1,500 ms and a 3,000 ms hold reported while still pressed, both buttons together, and a press shorter than the debounce delay | 20 presses of each button register exactly 20 events; each buzzer pattern is audible and identified correctly by a listener who did not see which one played |
| P2-R07 Point-to-point radio | None | 100 packets each way across a room arrive at 99% or better, with RSSI and SNR logged; the configuration dump matches FL1 in `constants.json`; conducted power at the antenna port is 20 dBm within the meter's tolerance on every board |
| P2-R08 Gateway forwarding | `p2_framing`: every Phase 1 framing vector, encoding and stream cases, through the shared framer | A Pi script sends 1,000 frames including maximum-length ones and receives every one back over the air through the echoing tracker; unplugging and replugging USB resumes forwarding without a reset, and `HEARTBEAT` counts the frames dropped while unplugged |
| P2-R09 Wiring | A check that every pin in the wiring document's table appears in `pin_config.h` with the same value, and the reverse | Review against the schematic; a teammate who did not wire the first tracker builds a working one from the document alone |

### Phase 2 gate

| Gate item | Test |
| --- | --- |
| P2-G1 Full-phase test | One tracker on the LiPo pack runs GNSS, the IMU at 50 Hz, battery readings, buttons, the buzzer, and a LoRa packet every 10 s to the gateway, which forwards to the Pi, for 30 minutes. The health records must show no reset, no watchdog trigger, no bus error, and free heap that stays within a fixed band after the first minute. |
| P2-G2 Bench smoke test | `tools/bench/smoke.py` exists, runs the same checks for 5 minutes, and passes on the Phase 2 firmware. |
| P2-G3 Battery assumption | Both battery milestones pass, or the proposal and the battery-life metric are updated in a merged PR before Phase 3 starts. |
| P2-G4 Regression | The Phase 1 suite passes and CI is green. |
| P2-G5 Decision conformance | The configuration dump matches decision 0004, the framer passes every Phase 1 framing vector, and the firmware pins match the wiring document. |
| P2-G6 Gate report | `tools/test-report/run.sh 2` writes `docs/test-reports/phase-2.md` with no failure or gap. |
