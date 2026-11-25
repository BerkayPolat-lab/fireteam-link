# Pi USB hardware bench

The Linux Pi hosts two independent USB devices. A Pico with male headers carries the Waveshare Pico-LoRa-SX1262 expansion board. The ESP development board uses a second USB data cable. This bench works on the Pi 3 B+ with its stock Raspbian 11 Python 3.9. The command-post package has its own Python 3.13 environment.

## Physical hookup

```text
Waveshare Pico-LoRa-SX1262
          │ two rows of Pico headers
          Pico ── USB data cable ── Pi USB-A port
           ESP ── USB data cable ── Pi USB-A port
```

1. Check the board markings. The Waveshare board has two long sockets. The mating Pico is a separate microcontroller board with a USB connector and two soldered rows of male pins. If you have only the expansion board, leave it aside and connect the ESP independently. Keep the Pi 3's 40-pin GPIO header clear. [Waveshare assembly photos and board features](https://www.waveshare.com/pico-lora-sx1262-868m.htm)
2. With the Pico unplugged and the battery disconnected, attach the supplied antenna. If the kit uses a pigtail, center its small coax plug over the radio socket and press straight down, then attach the antenna to the threaded end. Read the band from the board or order label (433M, 868M, or 915M). The repository's planned band is 915 MHz.
3. Match Pico pin 1 (GP0) and the opposite corner of the same end (pin 40, VBUS) to the corresponding positions on the Waveshare header diagram. Check that all 20 pins on each side line up before seating the boards. If the markings are unclear, photograph both sides before applying power. [Waveshare pinout](https://www.waveshare.com/wiki/Pico-LoRa-SX1262) · [Pico pinout, top view](https://pip-assets.raspberrypi.com/categories/610-raspberry-pi-pico/documents/RP-008309-DS-1-Pico-R3-A4-Pinout.pdf)
4. For a Pico already running MicroPython, connect its USB port normally. For a new Pico or one with unknown firmware, hold **BOOTSEL** while plugging the cable into the Pi, then release it once connected. This makes the bootloader visible over SSH for later identification and firmware selection. The bootloader appears as USB storage. Keep the battery disconnected for this bench check. [Raspberry Pi bootloader guide](https://www.raspberrypi.com/documentation/microcontrollers/pico-series.html)
5. Connect the ESP to a second Pi USB port using a data cable. If the board has separate USB sockets marked UART and USB, use the UART/programming socket for initial identification. Record the board name and revision printed on the PCB. USB bridge IDs identify the adapter, and esptool reports the chip family. The carrier model can still require a photo.

## Remote checks

On the prepared Pi, change to `~/fireteam-link/bench`. Run `sh inventory.sh` to list USB devices, serial endpoints, permissions, and available stable paths. Compare it with `before-usb.txt`, captured before hookup. A Pico in BOOTSEL mode appears in the USB list even without a serial endpoint. If a board fails to appear, check the cable supports data. To see recent attach and disconnect events, run `journalctl -k -b -n 60 --no-pager`.

Use the specific device path from the inventory in place of the example below. Choose each port separately when both boards are attached.

```sh
# ESP only. This identification command resets the ESP and reads its ROM.
.venv/bin/python -m esptool --port /dev/serial/by-id/ESP_PATH --no-stub read_mac

# Pico only, once it runs MicroPython. Report the firmware's board description.
.venv/bin/mpremote connect /dev/serial/by-id/PICO_PATH exec 'import os; print(os.uname().machine)'

# On a confirmed Pico with the Waveshare board seated, reset the radio and read GetStatus.
.venv/bin/mpremote connect /dev/serial/by-id/PICO_PATH run pico_sx1262_status.py
```

The last command runs in RAM and expects the SX126x standby status after reset. A pass checks the SPI command path. Frequency variant, antenna continuity and over-the-air operation require separate verification. [MicroPython remote execution](https://docs.micropython.org/en/latest/reference/mpremote.html) · [Waveshare schematic](https://files.waveshare.com/upload/d/d8/Pico-LoRa-SX1262_Sch.pdf) · [Semtech driver](https://github.com/Lora-net/sx126x_driver/blob/master/src/sx126x.c)

## Recreate on another Pi

With `usbutils` and `python3-venv` installed, copy this directory to the Pi, change into it, and run the following before attaching the boards. The environment can use the distro's ARM builds of Python libraries.

```sh
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --prefer-binary -r requirements.txt
.venv/bin/python -m esptool version
.venv/bin/mpremote --version
sh inventory.sh > before-usb.txt
```
