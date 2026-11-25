"""Run the Heltec Tracker V2 RAM bench image and reboot into the installed app."""

import argparse
import subprocess
import sys
import time
from pathlib import Path

import serial


def check_reply(port: str) -> str:
    with serial.Serial(port, 115200, timeout=0.5, write_timeout=1) as device:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            device.write(b"?")
            reply = device.readline(128).decode("ascii", errors="replace").strip()
            if reply.startswith("tracker-bench "):
                if reply.startswith("tracker-bench ESP_OK status="):
                    return reply
                raise RuntimeError(reply)
    raise TimeoutError("The RAM diagnostic did not reply on " + port)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("port", help="Serial device for the Heltec Wireless Tracker V2")
    parser.add_argument("image", type=Path, help="Path to the built tracker_usb_bench.bin")
    args = parser.parse_args()
    if not args.image.is_file():
        parser.error(f"Missing bench image: {args.image}")

    rom = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "--port", args.port, "--no-stub"]
    try:
        subprocess.run([*rom, "load_ram", str(args.image)], check=True)
        print(check_reply(args.port), flush=True)
    finally:
        # A ROM query with hard_reset boots the installed firmware, even after a failed check.
        subprocess.run([*rom, "--after", "hard_reset", "read_mac"], check=True)


if __name__ == "__main__":
    main()
