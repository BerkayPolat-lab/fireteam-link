# Pi USB hardware bench

The Linux Pi hosts two independent USB devices.
A Pico with male headers carries the Waveshare Pico-LoRa-SX1262 expansion board.
The ESP development board uses a second USB data cable.
The USB inventory has been tested on a Pi 3 B+ with Python 3.9 and a Pi 5 Model B with Debian 12 and Python 3.11.
The command-post package has its own Python 3.13 environment.

## Physical hookup

```text
Waveshare Pico-LoRa-SX1262
          │ two rows of Pico headers
          Pico ── USB data cable ── Pi USB-A port
           ESP ── USB data cable ── Pi USB-A port
```

1.
   Check the board markings.
   The Waveshare board has two long sockets.
   The mating Pico is a separate microcontroller board with a USB connector and two soldered rows of male pins.
   If you have only the expansion board, leave it aside and connect the ESP independently.
   Keep the Pi 3's 40-pin GPIO header clear. [Waveshare assembly photos and board features](https://www.waveshare.com/pico-lora-sx1262-868m.htm)
2.
   With the Pico unplugged and the battery disconnected, attach the supplied antenna.
   If the kit uses a pigtail, center its small coax plug over the radio socket and press straight down, then attach the antenna to the threaded end.
   Read the band from the board or order label (433M, 868M, or 915M).
   The repository's planned band is 915 MHz.
3.
   Match Pico pin 1 (GP0) and the opposite corner of the same end (pin 40, VBUS) to the corresponding positions on the Waveshare header diagram.
   Check that all 20 pins on each side line up before seating the boards.
   If the markings are unclear, photograph both sides before applying power. [Waveshare pinout](https://www.waveshare.com/wiki/Pico-LoRa-SX1262) · [Pico pinout, top view](https://pip-assets.raspberrypi.com/categories/610-raspberry-pi-pico/documents/RP-008309-DS-1-Pico-R3-A4-Pinout.pdf)
4.
   For a Pico already running MicroPython, connect its USB port normally.
   For a new Pico or one with unknown firmware, hold **BOOTSEL** while plugging the cable into the Pi, then release it once connected.
   This makes the bootloader visible over SSH for later identification and firmware selection.
   The bootloader appears as USB storage.
   Keep the battery disconnected for this bench check. [Raspberry Pi bootloader guide](https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html)
5.
   The reported ESP board marking matches the **Heltec Wireless Tracker V2**. It already carries an ESP32-S3, an SX1262 radio, and a GNSS receiver.
   With power disconnected, attach its LoRa antenna to the LoRa antenna connector (the GNSS connector is separate).
   Use a USB-A to USB-C data cable from the Pi to the tracker.
   USB supplies power for this check.
   The tracker can be connected by itself while the Waveshare module is still unpacked. [Heltec board photos and specifications](https://heltec.org/project/wireless-tracker-v2/)

## Remote checks

### Pi 5 with one Heltec board

On the Pi 5, the USB bench tools are in `~/fireteam-link/bench`.
From that directory, run `sh inventory.sh ./esp-usb-port` to check the attached board by its persistent USB identity.
This command checks that the Linux serial device exists and that the current account can read and write it.
It returns a nonzero exit status when the device is missing or inaccessible and leaves the serial port closed.
The `esp-usb-port` symlink was created on this Pi for the board present at setup.
On another Pi, pass the board's full `/dev/serial/by-id/...` path instead.

The initial Pi 5 inventory is in `pi5-usb-baseline.txt` in the bench directory.
The ROM identification record in `pi5-esp-identification.txt` shows an ESP32-S3 revision 0.2 with 2 MB embedded PSRAM and 16 MB flash.
The same USB serial identity was present after the ROM check reset the board.
The user confirmed the gateway's printed V4 marking and attached LoRa antenna during the Pi 5 setup.
The Wireless Tracker V2 connected to the Mac has USB serial identity `44:1B:F6:F7:85:A8` and 8 MB flash.
The board's printed Heltec revision and the radio have separate identification and test requirements.

### Wireless Tracker V2

For a tracker connected directly to a Mac, use the [tracker USB bench test](../../firmware/CLAUDE.md#heltec-wireless-tracker-v2-usb-bench-test).
A Pi that sees the tracker can run the same `check_tracker.py` using its bench virtual environment, the ESP32-S3 binary built on the Mac, and the Pi's own USB serial path.

On the prepared Pi 3 B+, the tested binary and runner are in `~/fireteam-link/bench/tracker-gnss/`.
When the Heltec appears in `sh inventory.sh`, use its actual serial device path in the following command.

```sh
cd ~/fireteam-link/bench/tracker-gnss
../.venv/bin/python check_tracker.py --gnss /dev/serial/by-id/HELTEC_PATH tracker_usb_bench.bin
```

For the stationary 60-second test, use `--acquisition` in place of `--gnss`.
An optional `--reference LAT LON` compares the final active observation with a phone placed beside the tracker.
Keep `gnss_accuracy.py` in the same directory as `check_tracker.py`.

On the prepared Pi, change to `~/fireteam-link/bench`.
Run `sh inventory.sh` to list USB devices, serial endpoints, permissions, and available stable paths.
Compare it with `before-usb.txt`, captured before hookup.
A Pico in BOOTSEL mode appears in the USB list even without a serial endpoint.
If a board fails to appear, check the cable supports data.
To see recent attach and disconnect events, run `journalctl -k -b -n 60 --no-pager`.

Use the specific device path from the inventory in place of the example below.
Choose each port separately when both boards are attached.

```sh
# ESP only. This identification command resets the ESP and reads its ROM.
.venv/bin/python -m esptool --port /dev/serial/by-id/ESP_PATH --no-stub read_mac

# Pico only, once it runs MicroPython. Report the firmware's board description.
.venv/bin/mpremote connect /dev/serial/by-id/PICO_PATH exec 'import os; print(os.uname().machine)'

# On a confirmed Pico with the Waveshare board seated, reset the radio and read GetStatus.
.venv/bin/mpremote connect /dev/serial/by-id/PICO_PATH run pico_sx1262_status.py
```

The last command runs in RAM and expects the SX126x standby status after reset.
A pass checks the SPI command path.
Frequency variant, antenna continuity and over-the-air operation require separate verification. [MicroPython remote execution](https://docs.micropython.org/en/latest/reference/mpremote.html) · [Waveshare schematic](https://files.waveshare.com/upload/d/d8/Pico-LoRa-SX1262_Sch.pdf) · [Semtech driver](https://github.com/Lora-net/sx126x_driver/blob/master/src/sx126x.c)

## Recreate on another Pi

With `usbutils` and `python3-venv` installed, copy this directory to the Pi, change into it, and run the following before attaching the boards.
The environment can use the distro's ARM builds of Python libraries.

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --prefer-binary -r requirements.txt
.venv/bin/python -m esptool version
.venv/bin/mpremote --version
sh inventory.sh > before-usb.txt
```
