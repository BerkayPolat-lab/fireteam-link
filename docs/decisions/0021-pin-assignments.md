# 0021: Pin assignments for the Tracker V2 and the WiFi LoRa 32 V4

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B1](../phase2-hardware-bringup-plan.md#b1-pins-from-the-schematic-of-the-exact-board-revision)
- **Answers:** "Document wiring and pin assignments for the tracker build" ([`plan.md` Phase 2](../plan.md#phase-2-hardware-bring-up))

This record is written for debugging.
Every pin the firmware touches is listed with what it does, the level that turns it on, where the value came from, how sure we are, what goes wrong if it is wrong, and how to check it on a real board.
Start with [Debugging by symptom](#debugging-by-symptom) when something does not work.

## Context

The firmware drives two boards whose pins are fixed by Heltec's schematics, plus three external parts on the tracker that we wire ourselves: the MPU-6050, the guarded SOS button, and the buzzer.
Heltec publishes schematics but no pin header file for ESP-IDF, so a wrong pin shows up only as a silent failure on the bench: a radio that reports success while nobody hears it, a GNSS that never sends a sentence, or a battery that reads zero.
The WiFi LoRa 32 V4 also changed its RF front end between revisions V4.2 and V4.3, and the two need different control pins.

## Decision

The pins live in one header per board, and nothing else in the firmware names a GPIO number:

- Tracker: [`firmware/tracker/main/pin_config.h`](../../firmware/tracker/main/pin_config.h)
- Gateway: [`firmware/gateway/main/pin_config.h`](../../firmware/gateway/main/pin_config.h)

The tables below are the reference for those headers.
`commandpost/tests/firmware/test_pin_config.py` fails if a table row and its header disagree, or if either has a pin the other lacks, so a pin changes in three places in one commit: the header, this record, and, for the tracker, [`docs/hardware/tracker-wiring.md`](../hardware/tracker-wiring.md).

### How to read the tables

- **Active** is the level that turns the function on; "input" pins are read, not driven.
- **Source** names where the value came from:
  - *Meshtastic*: the board's `variant.h` in the Meshtastic firmware (develop branch), which runs on these exact boards in the field: [Tracker V2](https://github.com/meshtastic/firmware/blob/develop/variants/esp32s3/heltec_wireless_tracker_v2/variant.h) and [V4](https://github.com/meshtastic/firmware/blob/develop/variants/esp32s3/heltec_v4/variant.h).
  - *espboards*: the [espboards Tracker V2 pinout](https://www.espboards.dev/esp32/heltec-wireless-tracker-v2/).
  - *Heltec*: the [V4 wiki](https://wiki.heltec.org/docs/devices/open-source-hardware/esp32-series/lora-32/wifi-lora-32-v4/) and the Heltec schematics linked from the product pages.
  - *Chosen*: picked by us for an external part; the reason is in [Why the external pins](#why-the-external-pins).
- **Confidence:**
  - *High*: two independent sources agree, or Meshtastic runs it on this board and the function cannot work otherwise.
  - *Medium*: one source, not yet confirmed on our boards.
  - *Low*: an assumption to be confirmed at the bench; the firmware makes it easy to flip.
- **If wrong** is the symptom you will see.
- **Verify** is the bench check, using the tracker's bench console (`fl>` prompt, see [`tools/bench/README.md`](../../tools/bench/README.md)) or a multimeter.

### Tracker V2 pins

Board: Heltec Wireless Tracker V2, ESP32-S3FN8 (8 MB in-package flash, no PSRAM), SX1262 radio, KCT8103L front end, UC6580 GNSS, ST7735S 160x80 display.

| Macro | GPIO | Function | Active | Source | Confidence | If wrong | Verify |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `FL_PIN_LORA_NSS` | 8 | SX1262 SPI chip select | Low (SPI driver) | Meshtastic, espboards | High | Boot record is followed by `{"t":"error","what":"radio"}`; RadioLib reports chip not found (-2) | `radio dump` returns `"sync_regs":[20,36]` |
| `FL_PIN_LORA_SCK` | 9 | SX1262 SPI clock | Output | Meshtastic, espboards | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_MOSI` | 10 | SX1262 SPI data in | Output | Meshtastic, espboards | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_MISO` | 11 | SX1262 SPI data out | Input | Meshtastic, espboards | High | Same as NSS; register reads return 0x00 or 0xFF | Same as NSS |
| `FL_PIN_LORA_RST` | 12 | SX1262 reset | Low = reset | Meshtastic, espboards | High | Radio never leaves reset: chip not found at boot | Same as NSS |
| `FL_PIN_LORA_BUSY` | 13 | SX1262 BUSY | Input, high = busy | Meshtastic (named `LORA_DIO2` there) | High | Every radio command times out; boot shows a radio error | Same as NSS |
| `FL_PIN_LORA_DIO1` | 14 | SX1262 interrupt (RX done, TX done, CAD done) | Input, rising edge | Meshtastic, espboards | High | Transmit may still work, but nothing is ever received: no `rx` records while the gateway sends | `radio send 5` from the gateway side shows `rx` records on the tracker |
| `FL_PIN_FEM_POWER` | 7 | KCT8103L supply switch (`VFEM_Ctrl`, an LDO enable) | High = powered | Meshtastic | High | `tx` records report `status 0` but nobody receives; receive is deaf | `rx` RSSI from the gateway at 1 m is stronger than -60 dBm; conducted power reaches 20 dBm |
| `FL_PIN_FEM_CSD` | 4 | KCT8103L chip enable (`CSD`) | High = enabled | Meshtastic | High | Same as `FEM_POWER` | Same as `FEM_POWER`; 3.3 V on GPIO4 with a meter |
| `FL_PIN_FEM_CTX` | 5 | KCT8103L `CTX`: transmit PA path, or receive LNA versus bypass | High in TX, low in RX | Meshtastic | High | Held high: receive goes through the bypass, about 20 dB less sensitive, so the bench link works and range collapses. Held low: weak transmit | RSSI each way at a fixed distance agrees within a few dB; a logic probe on GPIO5 pulses high only during `radio send` |
| `FL_PIN_GNSS_RX` | 33 | ESP32-S3 UART1 RX, from the UC6580 TX | Input | Meshtastic, espboards | High | `gnss types` shows no sentence types | `gnss types` lists `GNRMC` and `GNGGA` (or `GPRMC`, `GPGGA`) with rising counts |
| `FL_PIN_GNSS_TX` | 34 | ESP32-S3 UART1 TX, to the UC6580 RX | Output | Meshtastic, espboards | High | Phase 2 never sends commands, so nothing visible; Phase 3 configuration commands would be ignored | Swapping RX and TX makes `gnss types` empty |
| `FL_PIN_GNSS_RST` | 35 | UC6580 reset | Low = reset | Meshtastic (`GPS_RESET_MODE LOW`) | High | Held low: no sentences at all | `gnss restart 0` makes `gnss types` counts pause, then resume, and emits `gnss_ttff` once a fix returns |
| `FL_PIN_GNSS_PPS` | 36 | UC6580 one pulse per second | Input | Meshtastic, espboards | High | Not used in Phase 2; reserved so nothing else takes it | Oscilloscope: one pulse per second with a fix |
| `FL_PIN_VEXT` | 3 | Switched 3.3 V rail for the GNSS, its LNA, and the display | High = on | Meshtastic (`VEXT_ON_VALUE HIGH`) | High | Wrong polarity: GNSS silent and display dark | 3.3 V on the `Vext` pad with a meter; `gnss types` non-empty |
| `FL_PIN_BAT_ADC` | 1 | Battery divider output, ADC1 channel 0 | Analog input | Meshtastic, espboards | High | `bat` reads 0 or a fixed value whatever the supply | `bat` within 50 mV of a meter on the battery pads |
| `FL_PIN_BAT_ADC_CTRL` | 2 | Connects the battery divider | Pulled up = connected, pulled down = off; never driven | Meshtastic (`ADC_CTRL 2`, `ADC_USE_PULLUP`) | High | `bat` reads near 0 mV (divider never connected), or the battery drains through the divider between readings | `bat` tracks the meter; GPIO2 reads about 3.3 V during a reading and 0 V between readings |
| `FL_PIN_TFT_BL` | 21 | Display backlight (`TFT_LED_K`) | High = on (assumed, `CONFIG_FL_TFT_BL_ACTIVE_HIGH`) | Meshtastic (`TFT_BL 21`); level not stated there | Low | Backlight lit when it should be off: higher current and shorter battery life; or dark during the 30 s wake | In `mode load` the backlight is off at boot and lights for 30 s every 10 minutes; if inverted, set `FL_TFT_BL_ACTIVE_HIGH=n` in `menuconfig` |
| `FL_PIN_TFT_CS` | 38 | ST7735S SPI chip select (added in Phase 3) | Low = selected (SPI driver) | Meshtastic (`ST7735_CS 38`, `ST7735_SPI_HOST SPI3_HOST`) | High | The display stays blank or shows noise while everything else works | After boot the display shows the tracker ID, satellites, and battery; `display test` on the bench console fills it with colour bars |
| `FL_PIN_TFT_RST` | 39 | ST7735S reset (added in Phase 3) | Low = reset | Meshtastic (`ST7735_RESET 39`) | High | Held low: blank display | Same as `TFT_CS` |
| `FL_PIN_TFT_DC` | 40 | ST7735S data or command select (added in Phase 3) | Low = command, high = data | Meshtastic (`ST7735_RS 40`) | High | Commands read as pixels: noise, or a blank display | Same as `TFT_CS` |
| `FL_PIN_TFT_SCLK` | 41 | ST7735S SPI clock, on SPI3 (added in Phase 3) | Output | Meshtastic (`ST7735_SCK 41`) | High | Blank display | Same as `TFT_CS` |
| `FL_PIN_TFT_MOSI` | 42 | ST7735S SPI data (`SDA` on the panel), on SPI3 (added in Phase 3) | Output | Meshtastic (`ST7735_SDA 42`) | High | Blank display or noise | Same as `TFT_CS` |
| `FL_PIN_USER_BUTTON` | 0 | Onboard user button (cancel, acknowledge) | Low = pressed (internal pull-up) | Meshtastic (`BUTTON_PIN 0`), espboards | High | No `btn` records for the user button | `stream inputs on`, press: `{"t":"btn","button":"user",...}` |
| `FL_PIN_IMU_SDA` | 15 | MPU-6050 SDA (external) | Open drain, internal pull-up | Chosen | Medium | `imu` gives `"ok":0` and `fault` rises after 25 reads; the WHO_AM_I warning appears at boot | `imu` gives `"ok":1` and `az` near +1000 mg lying flat |
| `FL_PIN_IMU_SCL` | 16 | MPU-6050 SCL (external) | Open drain, internal pull-up | Chosen | Medium | Same as SDA | Same as SDA |
| `FL_PIN_SOS_BUTTON` | 17 | Guarded SOS button (external), to GND | Low = pressed (internal pull-up) | Chosen | Medium | No `btn` records for `sos`, or a press reads constantly (shorted to GND) | `stream inputs on`; a 1.5 s hold gives `press` then `hold` and a long tone |
| `FL_PIN_BUZZER` | 6 | Passive piezo buzzer (external), LEDC channel 1 | PWM, 50% duty | Chosen | Medium | Silence, or a click instead of a tone (an active buzzer was fitted) | `buzz sos 1`, `buzz message 1`, `buzz countdown 1`, `buzz error 1` sound different |

Related tracker settings in the same header:

| Macro | Value | Meaning | Source | Confidence |
| --- | --- | --- | --- | --- |
| `FL_LORA_TCXO_MV` | 1800 | TCXO supply that the SX1262 drives on DIO3 | Meshtastic (`SX126X_DIO3_TCXO_VOLTAGE 1.8`) | High |
| `FL_GNSS_BAUD` | 115200 | UC6580 UART rate at power-on | Meshtastic (`GPS_BAUDRATE 115200`) | High |
| `FL_IMU_I2C_ADDR` | 0x68 | MPU-6050 address with AD0 tied low | MPU-6050 data sheet | High |
| `FL_IMU_I2C_HZ` | 400000 | I2C fast mode | MPU-6050 data sheet; decision 0024 | High |

The SX1262's DIO2 drives the KCT8103L `CPS` input as the RF switch (`setDio2AsRfSwitch`), so `CPS` has no GPIO.

### Gateway pins

Board: Heltec WiFi LoRa 32 V4, ESP32-S3R2, 16 MB flash, SX1262 radio, native USB to the Pi (no CP2102).
The front end depends on the revision printed on the board, and the firmware selects it with the `FL_GATEWAY_REVISION` Kconfig choice (`idf.py -C gateway menuconfig`, "Fireteam Link gateway"); the boot record reports `"revision"`.

| Macro | GPIO | Function | Active | Source | Confidence | If wrong | Verify |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `FL_PIN_LORA_NSS` | 8 | SX1262 SPI chip select | Low (SPI driver) | Meshtastic, Heltec | High | LOG frame "SX1262 setup failed" and every `TX_RESULT` is 4 (radio error) | The radio record after `HELLO_REQ` shows `"sync_regs":[20,36]` |
| `FL_PIN_LORA_SCK` | 9 | SX1262 SPI clock | Output | Meshtastic, Heltec | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_MOSI` | 10 | SX1262 SPI data in | Output | Meshtastic, Heltec | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_MISO` | 11 | SX1262 SPI data out | Input | Meshtastic, Heltec | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_RST` | 12 | SX1262 reset | Low = reset | Meshtastic, Heltec | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_BUSY` | 13 | SX1262 BUSY | Input, high = busy | Meshtastic | High | Same as NSS | Same as NSS |
| `FL_PIN_LORA_DIO1` | 14 | SX1262 interrupt | Input, rising edge | Meshtastic, Heltec | High | `TX_RESULT` arrives but no `RADIO_RX` ever does | `HEARTBEAT` `rx_ok` rises while the tracker is in `mode load` |
| `FL_PIN_FEM_POWER` | 7 | Front-end supply switch (`VFEM_Ctrl`), both revisions | High = powered | Meshtastic | High | `TX_RESULT` OK but nothing arrives at the tracker | Tracker `rx` RSSI from the gateway at 1 m is stronger than -60 dBm |
| `FL_PIN_FEM_ENABLE` | 2 | GC1109 `EN` (V4.2) or KCT8103L `CSD` (V4.3) | High = enabled | Meshtastic | High | Same as `FEM_POWER` | Same as `FEM_POWER` |
| `FL_PIN_FEM_CPS_V4_2` | 46 | V4.2 only: GC1109 `CPS`, PA mode | High = full PA, held high | Meshtastic (`LORA_GC1109_PA_TX_EN 46`) | High | Low: transmit through the bypass at about the chip's own power, roughly 10 dB short of 20 dBm | Conducted power is 20 dBm; GPIO46 reads 3.3 V |
| `FL_PIN_FEM_CTX_V4_3` | 5 | V4.3 only: KCT8103L `CTX` | High in TX, low in RX | Meshtastic (`LORA_KCT8103L_PA_CTX 5`) | High | Same symptoms as the tracker's `FEM_CTX` | Same check as the tracker's `FEM_CTX` |
| `FL_PIN_VEXT` | 36 | Switched rail for the OLED and the antenna path boost | Low = on | Meshtastic (`VEXT_ENABLE 36`, "active low") | High | Weak receive and transmit, because the antenna path boost is off | 3.3 V on the `Vext` pad; RSSI each way agrees with the tracker's |
| `FL_PIN_USER_BUTTON` | 0 | Onboard user button; unused by the gateway | Low = pressed | Meshtastic | High | Not used | Not used; listed so it is never reassigned |

On the V4.2 the SX1262's DIO2 drives the GC1109 `CTX`; on the V4.3 it drives the KCT8103L `CPS`.
In both cases the firmware calls `setDio2AsRfSwitch` and never drives that line from a GPIO.
The gateway uses the TCXO setting `FL_LORA_TCXO_MV` 1800 (Meshtastic, High).

### Pins nobody may use

These pins are taken by the board or the chip, so no external part goes on them.

| GPIO | Board | Why |
| --- | --- | --- |
| 18 | Tracker | `LED_POWER` in the Meshtastic variant: drives an on-board LED supply |
| 19, 20 | Both | Native USB D- and D+: the tracker's console and the gateway's link to the Pi |
| 26 to 32 | Both | Connected to the in-package flash and PSRAM |
| 43, 44 | Both | UART0 TX and RX: the gateway's console and the boot log |

GPIO 0, 3, 45, and 46 are the ESP32-S3's strapping pins.
The boards already use 0 and 3 (the tracker's user button and `Vext`) and 46 (the V4.2 gateway's `CPS`), so no external part may pull any of them at power-on.
GPIO37 on the tracker is free and is the first spare for a later external part.

### Why the external pins

- The IMU, the SOS button, and the buzzer need four GPIOs on the tracker's headers that the board does not already use.
  The free header pins on the V2 are 6, 15, 16, 17, and 37 (espboards, checked against the Meshtastic variant).
- SDA 15 and SCL 16 are next to each other on the header, so the IMU's four wires stay in one short bundle.
- GPIO15 and GPIO16 are also the ESP32-S3's optional 32 kHz crystal pins.
  They are usable only because the V2 does not fit that crystal; check the schematic of your board revision if I2C fails with both wires correct.
- SOS on 17 and the buzzer on 6 avoid every strapping pin, so neither part can change how the board boots.
- 37 stays free for the first part a later phase adds.

## Debugging by symptom

| Symptom | Pins to check first | Then |
| --- | --- | --- |
| Boot shows a radio error, or `sync_regs` are not `[20,36]` | `LORA_NSS`, `SCK`, `MOSI`, `MISO`, `RST`, `BUSY` | Reflash the right project: the tracker image on a V4 board fails this way |
| Transmit reports OK but the other board hears nothing | `FEM_POWER`, `FEM_CSD` or `FEM_ENABLE`, gateway `VEXT` | Check the antenna is fitted, and that the gateway revision in its boot record matches the board |
| The link works across the bench but dies at a few metres | Tracker `FEM_CTX`, gateway `FEM_CTX_V4_3` or `FEM_CPS_V4_2` | Compare RSSI each way: a 10 to 20 dB imbalance points at the weaker board's front end |
| Never any `rx` records, while `tx` works | `LORA_DIO1` | Check that the other board actually transmits (`HEARTBEAT` `tx_ok` on the gateway) |
| `gnss types` is empty | `VEXT`, `GNSS_RST`, `GNSS_RX` | Try `gnss restart 2`; a dark display too means `Vext` is off |
| GNSS sentences arrive but never a fix | None: wiring is correct | Go outdoors with open sky; the bound is in decision 0023 |
| `bat` reads near zero or never changes | `BAT_ADC_CTRL`, `BAT_ADC` | Measure GPIO2 during a reading (about 3.3 V expected) |
| `imu` shows `"ok":0` | `IMU_SDA`, `IMU_SCL`, sensor `VCC` and `GND`, `AD0` to `GND` | Swap SDA and SCL once; check for a 32 kHz crystal on the board |
| A button gives no events, or events without presses | `SOS_BUTTON` or `USER_BUTTON` | A button shorted to GND reads as held forever; the board enters download mode if the user button is held at power-on |
| The buzzer clicks or stays silent | `BUZZER` | Fit a passive piezo, not an active buzzer; check the transistor if one is used |
| Battery life far below the estimate | `TFT_BL` level, `BAT_ADC_CTRL` | Watch the backlight in `mode load`: it must be off except for 30 s every 10 minutes |

## Alternatives considered

| Option | Why not |
| --- | --- |
| Use Heltec's Arduino board definitions as the pin source | Not available to ESP-IDF, and they do not cover the front-end control lines |
| Leave the V4 front-end pins at their reset state, as many examples do | A RadioLib discussion reports links where transmit succeeds and nothing is received until the enable line is driven ([RadioLib #1665](https://github.com/jgromes/RadioLib/discussions/1665)) |
| One gateway image that detects the revision | There is no documented way to read the revision from the board; a wrong guess fails silently, while a Kconfig choice is printed in the boot record |
| IMU on GPIO 37 and 6, buttons elsewhere | Splits the I2C pair across the header and uses the only spare pin |
| Drive `BAT_ADC_CTRL` as an output, as the V4 does | The V2 switches its divider through weak pulls in Meshtastic, which runs on this board; driving the pin is unproven there |

## Consequences

- Pins have one home per board, and a test stops the documents and the firmware from drifting apart.
- Two values are not yet proven on our hardware: the backlight level (Low) and the absence of a 32 kHz crystal on GPIO15 and GPIO16 (Medium).
  Both have a bench check above, and the backlight level is a `menuconfig` option, so a wrong guess costs one rebuild.
- Flashing the gateway with the wrong revision does not fail at boot; the boot record's `"revision"` and the conducted power check catch it.

## Departures

- The plan's B1 said to read each board's schematic for every pin.
  The schematics were used for the board facts, and the Meshtastic variant files, which run on these exact boards, are cited as the primary source because they also record the front-end control levels that the schematics leave implicit.
- `BAT_ADC_CTRL` is switched with pull resistors rather than driven, following Meshtastic, because that is the configuration proven on the V2.

## Verified by

- Phase 2: `commandpost/tests/firmware/test_pin_config.py::test_decision_table_matches_header` (tracker and gateway)
- Phase 2: `commandpost/tests/firmware/test_pin_config.py::test_wiring_document_matches_tracker_header`
- Phase 2: `commandpost/tests/firmware/test_pin_config.py::test_no_pin_is_assigned_twice`
- Phase 2: `commandpost/tests/firmware/test_pin_config.py::test_no_reserved_pin_is_used`
- CI: the Command post job runs these tests; the Firmware job builds both headers into the images.
- Phase 2 bench: `tools/bench/wiring_rebuild.py` records a teammate's rebuild from [`docs/hardware/tracker-wiring.md`](../hardware/tracker-wiring.md) alone, which must pass the smoke test.
- Phase 2 bench: every "Verify" cell above during the bench runs, and the conducted power measurement in decision 0028.
