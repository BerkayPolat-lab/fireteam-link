# Tracker wiring

This document is everything needed to build a Fireteam Link tracker from parts.
It is the reference for the Phase 2 wiring milestone: a teammate who did not wire the first tracker must be able to build a working one from this page alone.
Why each pin was chosen, and how to debug a wrong one, is in [decision 0021](../decisions/0021-pin-assignments.md).

## Parts

| Part | Quantity | Notes |
| --- | --- | --- |
| Heltec Wireless Tracker V2 | 1 | Check "V2" on the board; the V1.1 has a different radio front end |
| MPU-6050 breakout (GY-521 or equivalent) | 1 | The breakout's own regulator and pull-ups are fine on 3.3 V |
| Guarded momentary push button (normally open, with a flip cover) | 1 | The guard prevents accidental SOS |
| Passive piezo buzzer, about 2.7 kHz resonance | 1 | Passive, not active: an active buzzer only clicks on the PWM signal |
| 100 Ω resistor | 1 | In series with a piezo disc |
| NPN transistor (S8050 or 2N2222), 1 kΩ resistor, 1N4148 diode | 1 each | Only for a magnetic buzzer drawing more than 20 mA |
| JLJLUP 3.7 V LiPo pack | 1 | See [Battery](#battery) before connecting it |
| 915 MHz LoRa antenna | 1 | Always fitted before the radio transmits |
| Hook-up wire, 26 to 28 AWG | As needed | Keep the four I2C wires under 15 cm |

## External connections

Solder to the tracker's header pads labelled with the GPIO number.
`3V3` and `GND` are the header's 3.3 V and ground pads.

| From | To tracker | Wire colour (suggested) |
| --- | --- | --- |
| MPU-6050 `VCC` | `3V3` | Red |
| MPU-6050 `GND` | `GND` | Black |
| MPU-6050 `SDA` | GPIO15 | Blue |
| MPU-6050 `SCL` | GPIO16 | Yellow |
| MPU-6050 `AD0` | `GND` (address 0x68) | Black |
| SOS button, one leg | GPIO17 | Orange |
| SOS button, other leg | `GND` | Black |
| Piezo `+` (through the 100 Ω resistor) | GPIO6 | Green |
| Piezo `-` | `GND` | Black |

The SOS button needs no resistor: the firmware enables the GPIO's internal pull-up, so the pin reads low while the button is pressed.
Leave `INT`, `XDA`, and `XCL` on the MPU-6050 unconnected.
For a tracker already wired with `SDA` on GPIO16 and `SCL` on GPIO15, enable **Swap the MPU-6050 SDA and SCL pins** in the tracker firmware configuration (`CONFIG_FL_IMU_SWAP_I2C_PINS=y`).
The tracker can power the breakout from `Vext` during a USB bench test. A GNSS restart also cycles the sensor's power when the breakout uses that rail.
For the T3 bench wiring, enable `CONFIG_FL_BUZZER_ON_GPIO47=y` and connect the passive piezo through the 100 Ω series resistor to GPIO47 (J1 pin 18).

For a magnetic buzzer instead of a piezo disc: GPIO6 to the transistor's base through 1 kΩ, emitter to `GND`, buzzer between `3V3` and the collector, and the diode across the buzzer with its cathode to `3V3`.

## Complete tracker pin map

Every GPIO the firmware uses, on the board and external.
This table must match [`firmware/tracker/main/pin_config.h`](../../firmware/tracker/main/pin_config.h); a test fails if they differ.

| Macro | GPIO | Connected to |
| --- | --- | --- |
| `FL_PIN_LORA_NSS` | 8 | SX1262 chip select (on board) |
| `FL_PIN_LORA_SCK` | 9 | SX1262 SPI clock (on board) |
| `FL_PIN_LORA_MOSI` | 10 | SX1262 SPI data in (on board) |
| `FL_PIN_LORA_MISO` | 11 | SX1262 SPI data out (on board) |
| `FL_PIN_LORA_RST` | 12 | SX1262 reset (on board) |
| `FL_PIN_LORA_BUSY` | 13 | SX1262 BUSY (on board) |
| `FL_PIN_LORA_DIO1` | 14 | SX1262 interrupt (on board) |
| `FL_PIN_FEM_POWER` | 7 | KCT8103L supply switch (on board) |
| `FL_PIN_FEM_CSD` | 4 | KCT8103L enable (on board) |
| `FL_PIN_FEM_CTX` | 5 | KCT8103L transmit or receive select (on board) |
| `FL_PIN_GNSS_RX` | 33 | UC6580 TX (on board) |
| `FL_PIN_GNSS_TX` | 34 | UC6580 RX (on board) |
| `FL_PIN_GNSS_RST` | 35 | UC6580 reset (on board) |
| `FL_PIN_GNSS_PPS` | 36 | UC6580 pulse per second (on board) |
| `FL_PIN_VEXT` | 3 | Switched 3.3 V rail for the GNSS and the display (on board) |
| `FL_PIN_BAT_ADC` | 1 | Battery divider output (on board) |
| `FL_PIN_BAT_ADC_CTRL` | 2 | Battery divider switch (on board) |
| `FL_PIN_TFT_CS` | 38 | Display chip select (on board) |
| `FL_PIN_TFT_RST` | 39 | Display reset (on board) |
| `FL_PIN_TFT_DC` | 40 | Display data or command select (on board) |
| `FL_PIN_TFT_SCLK` | 41 | Display SPI clock (on board) |
| `FL_PIN_TFT_MOSI` | 42 | Display SPI data (on board) |
| `FL_PIN_TFT_BL` | 21 | Display backlight (on board) |
| `FL_PIN_USER_BUTTON` | 0 | Onboard user button (on board) |
| `FL_PIN_IMU_SDA` | 15 | MPU-6050 `SDA` (external) |
| `FL_PIN_IMU_SCL` | 16 | MPU-6050 `SCL` (external) |
| `FL_PIN_SOS_BUTTON` | 17 | SOS button to `GND` (external) |
| `FL_PIN_BUZZER` | 6 | Piezo buzzer (external) |

Do not connect anything to GPIO18 (on-board LED supply), GPIO19 and GPIO20 (USB), GPIO38 to GPIO42 (display), or GPIO43 and GPIO44 (UART0).
GPIO37 is the only free spare.

## Battery

Do these checks before the pack touches the board; they are the Phase 2 LiPo milestone ([decision 0026](../decisions/0026-lipo-pack.md)).

1. With a multimeter on the pack's plug, find `+` and `-`, and compare them with the `+` and `-` marked next to the tracker's 1.25 mm two-pin battery connector.
2. If the plug does not fit, or the polarity is reversed, make a short adapter and measure its polarity again at the tracker end.
3. Record both checks with `tools/bench/record.py lipo` before connecting.

Never connect a pack whose polarity you have not measured: a reversed LiPo destroys the board's charger.

## Things that will catch you out

- Holding the user button (GPIO0) while plugging in USB starts the ESP32-S3 in download mode, so the firmware does not run; release it and press reset.
- Do not transmit without the antenna fitted: the front end amplifies to about 28 dBm and can be damaged without a load.
- The display and GNSS share the `Vext` rail, so a dark display together with no GNSS sentences means `Vext` is off, not that both parts failed.

## Check the build

Flash the bring-up firmware and open the console, following [`firmware/CLAUDE.md`](../../firmware/CLAUDE.md), then type these commands at the `fl>` prompt.

| Command | Expected |
| --- | --- |
| `imu` | `"ok":1`, and `az` near 1000 mg with the board lying flat, display up |
| `stream inputs on`, then hold SOS for 2 s | `btn` records `press` then `hold`, and one long tone |
| `buzz message 1` | Two short chirps |
| `bat` | `mv` within 50 mV of a multimeter on the battery pads |
| `gnss types` | `RMC` and `GGA` sentence counts that rise each time you repeat it |
| `radio dump` | `"sync_regs":[20,36]` and the FL1 settings |

Then run the bench smoke test, `tools/bench/smoke.py` (see [`tools/bench/README.md`](../../tools/bench/README.md)); a tracker that passes it is built correctly.
