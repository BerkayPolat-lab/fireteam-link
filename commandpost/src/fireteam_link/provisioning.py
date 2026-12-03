"""Provision or revoke a development tracker on the Pi, keeping keys on that machine."""

import argparse
import csv
import fcntl
import json
import os
import re
import secrets
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fireteam_link.ingest.keystore import parse_keystore

PARTITION_SIZE = 0x3000
MAC = re.compile(r"(?i)\b(?:[a-f0-9]{2}:){5}[a-f0-9]{2}\b")


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save_private(path: Path, value: object) -> None:
    owner = path.stat() if path.exists() else None
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as output:
        temp = Path(output.name)
        try:
            if owner and (owner.st_uid, owner.st_gid) != (os.geteuid(), os.getegid()):
                os.fchown(output.fileno(), owner.st_uid, owner.st_gid)
            json.dump(value, output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
            os.replace(temp, path)
            sync_directory(path.parent)
        finally:
            temp.unlink(missing_ok=True)


def load_private(path: Path) -> Any:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError(f"{path.name} must be a regular mode-0600 file")
    return json.loads(path.read_text())


def edit_keystore(
    path: Path,
    dev: int,
    *,
    label: str | None = None,
    net: int = 1,
    mac: str | None = None,
    relay: bool = True,
    program: Callable[[dict[str, Any]], None] | None = None,
) -> int:
    if not 1 <= dev <= 253 or not 1 <= net <= 255:
        raise ValueError("device ID must be 1 to 253 and network ID 1 to 255")
    lock_path = path.with_name(f".{path.name}.lock")
    flags = os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW
    with os.fdopen(os.open(lock_path, flags, 0o600), "r+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = load_private(path) if path.exists() else []
        parse_keystore(rows)
        current = next((r for r in rows if r["dev_id"] == dev), None)
        staged = path.with_name(f".{path.name}.{dev}.pending")
        if program is None:
            if staged.exists():
                raise ValueError("finish the pending provisioning before revoking this tracker")
            if current is None:
                raise ValueError("unknown tracker")
            current["enabled"] = False
            save_private(path, rows)
            return int(current["key_ver"])
        intent = {"mac": mac, "net_id": net, "label": label, "relay": relay}
        if staged.exists():
            pending = load_private(staged)
            if pending["intent"] != intent:
                raise ValueError("retry the pending write with the original tracker and arguments")
            entry = pending["device"]
            parse_keystore([entry])
            base = pending["previous_version"]
            version = current["key_ver"] if current else 0
            if entry["dev_id"] != dev or (version != base and current != entry):
                raise ValueError("keystore changed during pending provisioning")
        else:
            base = current["key_ver"] if current else 0
            entry = {
                "dev_id": dev,
                "label": label,
                "key_ver": base + 1,
                "aes_key": secrets.token_hex(16),
                "enabled": True,
            }
            parse_keystore([entry])
            save_private(staged, {"device": entry, "intent": intent, "previous_version": base})
        if current != entry:
            program({**entry, **intent})
            updated = [r for r in rows if r["dev_id"] != dev] + [entry]
            save_private(path, sorted(updated, key=lambda r: r["dev_id"]))
        staged.unlink()
        sync_directory(path.parent)
        return int(entry["key_ver"])


def run_vendor(args: list[str]) -> str:
    result = subprocess.run(args, capture_output=True, text=True, timeout=90, check=False)
    if result.returncode != 0:
        # Tool output can include input paths or data. Keep failure messages free of key material.
        raise ValueError(
            f"vendor tool failed (exit {result.returncode}); inspect the USB connection"
        )
    return result.stdout


def program_tracker(args: argparse.Namespace, data: dict[str, Any]) -> None:
    interpreter = str(args.tool_python)
    identity = run_vendor(
        [interpreter, "-m", "esptool", "--chip", "esp32s3", "--port", args.port, "read_mac"]
    )
    matches = {match.lower() for match in MAC.findall(identity)}
    if matches != {args.chip_mac}:
        raise ValueError("USB tracker MAC does not match the selected board")
    component = args.idf_path / "components"
    parttool = [
        interpreter,
        str(component / "partition_table/parttool.py"),
        "--quiet",
        "--port",
        args.port,
    ]
    info = run_vendor(
        [
            *parttool,
            "get_partition_info",
            "--partition-name",
            "fl_keys",
            "--info",
            "type",
            "subtype",
            "offset",
            "size",
            "encrypted",
            "readonly",
        ]
    )
    # parttool prints esptool's progress first; the six values are its last words.
    if info.split()[-6:] != ["1", "2", "0x210000", "0x3000", "False", "True"]:
        raise ValueError(
            "the connected tracker does not have the expected development fl_keys partition"
        )
    with tempfile.TemporaryDirectory(dir=args.keystore.parent, prefix=".fl-provision-") as path:
        folder = Path(path)
        source = folder / "identity.csv"
        image, readback = folder / "image.bin", folder / "readback.bin"
        with source.open("w", newline="") as stream:
            source.chmod(0o600)
            writer = csv.writer(stream)
            writer.writerow(("key", "type", "encoding", "value"))
            writer.writerow(("fl_id", "namespace", "", ""))
            for key, encoding in (
                ("net_id", "u8"),
                ("dev_id", "u8"),
                ("key_ver", "u16"),
                ("aes_key", "hex2bin"),
                ("relay", "u8"),
            ):
                value = int(data[key]) if key == "relay" else data[key]
                writer.writerow((key, "data", encoding, value))
            if args.battery_calibration:
                writer.writerow(("fl_cal", "namespace", "", ""))
                for key, value in zip(
                    ("bat_gain_ppm", "bat_off_mv"), args.battery_calibration, strict=True
                ):
                    writer.writerow((key, "data", "i32", value))
        generator = component / "nvs_flash/nvs_partition_generator/nvs_partition_gen.py"
        run_vendor(
            [interpreter, str(generator), "generate", str(source), str(image), hex(PARTITION_SIZE)]
        )
        image.chmod(0o600)
        run_vendor(
            [
                *parttool,
                "write_partition",
                "--partition-name",
                "fl_keys",
                "--input",
                str(image),
                "--ignore-readonly",
            ]
        )
        run_vendor(
            [*parttool, "read_partition", "--partition-name", "fl_keys", "--output", str(readback)]
        )
        if readback.read_bytes() != image.read_bytes():
            raise ValueError("flash read-back did not match; retry the staged provisioning")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--keystore", type=Path, default=Path("/etc/fireteam-link/keystore.json"))
    sub = parser.add_subparsers(dest="action", required=True)
    provision = sub.add_parser("provision")
    provision.add_argument("--dev-id", type=int, required=True)
    provision.add_argument("--label", required=True)
    provision.add_argument("--net-id", type=int, default=1)
    provision.add_argument("--port", required=True)
    provision.add_argument("--chip-mac", type=str.lower, required=True)
    provision.add_argument("--idf-path", type=Path, required=True)
    provision.add_argument("--tool-python", type=Path, default=Path(sys.executable))
    provision.add_argument("--no-relay", action="store_true")
    provision.add_argument(
        "--battery-calibration", type=int, nargs=2, metavar=("GAIN_PPM", "OFFSET_MV")
    )
    revoke = sub.add_parser("revoke")
    revoke.add_argument("--dev-id", type=int, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "provision":
            if not MAC.fullmatch(args.chip_mac):
                raise ValueError("enter the ESP32-S3 MAC printed by esptool read_mac")
            cal = args.battery_calibration
            if cal and not (500_000 <= cal[0] <= 1_500_000 and -1000 <= cal[1] <= 1000):
                raise ValueError("battery calibration outside the supported range")
            version = edit_keystore(
                args.keystore,
                args.dev_id,
                label=args.label,
                net=args.net_id,
                mac=args.chip_mac,
                relay=not args.no_relay,
                program=lambda data: program_tracker(args, data),
            )
        else:
            version = edit_keystore(args.keystore, args.dev_id)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Provisioning failed: {exc}\n")
    print(f"Tracker {args.dev_id} updated at key version {version}. Restart ingest to apply it.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
