"""MicroPython bench check for a Pico carrying Waveshare's Pico-LoRa-SX1262."""

import sys

if sys.platform != "rp2":
    raise SystemExit("Run on the Pico using mpremote.")

from machine import SPI, Pin
from time import sleep_ms, ticks_diff, ticks_ms

# GPIO numbers refer to the Pico expansion header.
cs = Pin(3, Pin.OUT, value=1)
busy = Pin(2, Pin.IN)
reset = Pin(15, Pin.OUT, value=1)
spi = SPI(
    1, baudrate=1_000_000, polarity=0, phase=0,
    sck=Pin(10), mosi=Pin(11), miso=Pin(12),
)
try:
    reset.low()
    sleep_ms(2)
    reset.high()
    sleep_ms(10)
    start = ticks_ms()
    while busy.value():
        if ticks_diff(ticks_ms(), start) >= 1000:
            raise RuntimeError("BUSY stayed high after reset. Check seating and power.")
        sleep_ms(1)

    reply = bytearray(2)
    cs.low()
    spi.write_readinto(b"\xc0\x00", reply)  # GetStatus and one dummy byte
    cs.high()
    status = reply[1]
    mode = (status >> 4) & 0x07
    if mode != 2:
        raise RuntimeError("Expected STBY_RC after reset, got status 0x%02x" % status)
    print("SPI check passed. SX126x reported STBY_RC (0x%02x)." % status)
finally:
    cs.high()
    spi.deinit()
