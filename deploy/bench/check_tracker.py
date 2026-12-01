"""Run the Heltec Tracker V2 RAM bench image and reboot into the installed app."""

import argparse
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

import serial
from gnss_accuracy import summarize_sample


def check_usb_echo(device: serial.Serial) -> str:
    payloads = [b"", b"\x00", bytes(range(31)), bytes(range(64)), bytes(range(256))]
    for payload in payloads:
        packet = len(payload).to_bytes(2, "little") + payload
        device.write(b"E" + packet)
        reply = bytearray()
        deadline = time.monotonic() + 3
        while len(reply) < len(packet) and time.monotonic() < deadline:
            reply.extend(device.read(len(packet) - len(reply)))
        if bytes(reply) != packet:
            raise RuntimeError(
                f"USB echo mismatch for {len(payload)}-byte payload: {bytes(reply[:32]).hex()}"
            )
    return f"USB echo passed: {len(payloads)} payloads, all 256 byte values"


def check_gnss(device: serial.Serial, acquisition: bool,
               reference: Optional[tuple[float, float]]) -> str:
    device.write(b"F" if acquisition else b"G")
    deadline = time.monotonic() + (68 if acquisition else 18)
    while time.monotonic() < deadline:
        reply = device.readline(320).decode("ascii", errors="replace").strip()
        if acquisition and reply.startswith("gnss-fix "):
            return summarize_sample(reply, reference)
        if not reply.startswith("gnss-bench "):
            continue
        if acquisition:
            raise RuntimeError(f"Expected a one-minute acquisition response, received: {reply}")
        match = re.fullmatch(r"gnss-bench bytes=(\d+) active=(\d+) void=(\d+)", reply)
        if not match or int(match[2]) + int(match[3]) == 0:
            raise RuntimeError(f"No usable RMC sample: {reply}")
        return reply
    raise TimeoutError("No GNSS sample returned by the RAM diagnostic")


def check_reply(port: str, gnss: bool = False, acquisition: bool = False,
                reference: Optional[tuple[float, float]] = None, usb_echo: bool = False) -> str:
    with serial.Serial(port, 115200, timeout=0.5, write_timeout=1) as device:
        deadline = time.monotonic() + 8
        device.write(b"?")
        while time.monotonic() < deadline:
            reply = device.readline(128).decode("ascii", errors="replace").strip()
            if not reply:
                device.write(b"?")
            if reply.startswith("tracker-bench "):
                if reply.startswith("tracker-bench ESP_OK status="):
                    if usb_echo:
                        return reply + "\n" + check_usb_echo(device)
                    if gnss or acquisition:
                        return reply + "\n" + check_gnss(device, acquisition, reference)
                    return reply
                raise RuntimeError(reply)
    raise TimeoutError("The RAM diagnostic did not reply on " + port)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="Serial device for the Heltec Wireless Tracker V2")
    parser.add_argument("image", type=Path, help="Path to the built tracker_usb_bench.bin")
    samples = parser.add_mutually_exclusive_group()
    samples.add_argument("--gnss", action="store_true", help="Sample the onboard GNSS UART for 12 s")
    samples.add_argument("--acquisition", action="store_true", help="Observe fixes for 60 s")
    samples.add_argument("--usb-echo", action="store_true",
                         help="Check binary USB payloads up to 256 bytes")
    parser.add_argument("--reference", type=float, nargs=2, metavar=("LAT", "LON"),
                        help="Phone reference in decimal degrees for the stationary acquisition test")
    args = parser.parse_args()
    if not args.image.is_file():
        parser.error(f"Missing bench image: {args.image}")
    if args.reference is not None:
        lat, lon = args.reference
        if not args.acquisition or not (-90 <= lat <= 90 and -180 <= lon <= 180):
            parser.error("--reference requires --acquisition and valid latitude and longitude")

    rom = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "--port", args.port, "--no-stub"]
    try:
        subprocess.run([*rom, "load_ram", str(args.image)], check=True)
        result = check_reply(args.port, args.gnss, args.acquisition, args.reference, args.usb_echo)
        print(result, flush=True)
    finally:
        # A ROM query with hard_reset boots the installed firmware, even after a failed check.
        subprocess.run([*rom, "--after", "hard_reset", "read_mac"], check=True)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, TimeoutError) as exc:
        sys.exit(str(exc))
