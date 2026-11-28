#!/usr/bin/env python3
"""Fails if a development firmware configuration would burn security eFuses (decision 0007).

Flash and NVS encryption stay off on every board until Phase 12. Enabling either one, or secure
boot, burns eFuses irreversibly the first time a board boots, so this check covers every ESP-IDF
configuration under firmware/:

- sdkconfig.defaults files (the reviewed configuration) and generated sdkconfig files (the
  effective configuration after a build, so options switched on as dependencies are caught),
- partition tables, where an `encrypted` flag would only make sense with flash encryption.

The Phase 12 field build is the only exception. It must live in files whose name ends in
`.field` (for example firmware/tracker/sdkconfig.defaults.field), which development builds never
read. Standard library only:

    python3 tools/ci/check_flash_encryption_off.py [--root PATH]
"""

import argparse
import re
import sys
from pathlib import Path

FORBIDDEN = {
    "CONFIG_SECURE_FLASH_ENC_ENABLED": "flash encryption",
    "CONFIG_NVS_ENCRYPTION": "NVS encryption",
    "CONFIG_SECURE_BOOT": "secure boot",
}
ENABLED = re.compile(r"^\s*(CONFIG_[A-Z0-9_]+)\s*=\s*y\s*$", re.MULTILINE)


def config_files(firmware: Path) -> list[Path]:
    files = [
        p
        for p in firmware.rglob("*")
        if p.is_file()
        and (p.name.startswith("sdkconfig") or (p.suffix == ".csv" and "partition" in p.name))
        and not p.name.endswith((".field", ".old"))
        and "build" not in p.relative_to(firmware).parts
        and "managed_components" not in p.parts
    ]
    return sorted(files)


def check(root: Path) -> list[str]:
    firmware = root / "firmware"
    findings = []
    for path in config_files(firmware):
        rel = path.relative_to(root).as_posix()
        text = path.read_text(errors="replace")
        if path.suffix == ".csv":
            for n, line in enumerate(text.splitlines(), 1):
                fields = [f.strip() for f in line.split("#", 1)[0].split(",")]
                if len(fields) >= 6 and "encrypted" in fields[5].split(":"):
                    findings.append(f"{rel}:{n}: partition marked encrypted")
            continue
        for match in ENABLED.finditer(text):
            name = match.group(1)
            if name in FORBIDDEN:
                line = text.count("\n", 0, match.start()) + 1
                findings.append(f"{rel}:{line}: {name}=y enables {FORBIDDEN[name]}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    root = args.root.resolve()
    findings = check(root)
    for f in findings:
        print(f"flash encryption check: {f}", file=sys.stderr)
    if findings:
        print("Development builds must keep flash and NVS encryption off.", file=sys.stderr)
        return 1
    checked = len(config_files(root / "firmware"))
    print(f"flash encryption check: {checked} configuration files, all with encryption off")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
