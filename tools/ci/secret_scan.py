#!/usr/bin/env python3
"""Fails if device key material is committed (decision 0007).

Scans the files git tracks (or every file under --root when it is not a git checkout) for the
provisioning formats in deploy/provisioning/README.md:

- any file under deploy/provisioning/keys/ (the provisioning tool's working folder),
- NVS partition images and keystores by name (*-keys.bin, *.keystore, keystore.json),
- the Mosquitto password file and the API config holding the operator passphrase hash,
- an NVS provisioning CSV line with a real key: aes_key,data,hex2bin,<32 hex digits>,
- a keystore entry with a real key: "aes_key": "<32 hex digits>",
- PEM private keys.

The test vectors use the field name key_hex for their test-only keys, so they never match.
Standard library only, so CI can run it with any Python 3:

    python3 tools/ci/secret_scan.py [--root PATH]
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

PATH_RULES = [
    (re.compile(r"(^|/)deploy/provisioning/keys/(?!\.gitkeep$)"), "provisioning working folder"),
    (re.compile(r"-keys\.bin$"), "NVS key partition image"),
    (re.compile(r"(\.keystore|(^|/)keystore\.json)$"), "Pi keystore"),
    (re.compile(r"(^|/)fireteam\.passwd$"), "Mosquitto password file"),
    (re.compile(r"(^|/)api\.toml$"), "operator passphrase hash"),
]
CONTENT_RULES = [
    (re.compile(rb"aes_key\s*,\s*data\s*,\s*hex2bin\s*,\s*[0-9A-Fa-f]{32}"), "NVS key CSV line"),
    (re.compile(rb"\"aes_key\"\s*:\s*\"[0-9A-Fa-f]{32}\""), "keystore entry"),
    (re.compile(rb"-----BEGIN [A-Z ]*PRIVATE KEY-----"), "PEM private key"),
]


def tracked_files(root: Path) -> list[Path]:
    try:
        out = subprocess.run(
            ["git", "ls-files", "-z"], cwd=root, check=True, capture_output=True
        ).stdout
        return [root / p for p in out.decode().split("\0") if p]
    except (subprocess.CalledProcessError, FileNotFoundError):
        return [p for p in root.rglob("*") if p.is_file() and ".git" not in p.parts]


def scan(root: Path) -> list[str]:
    findings = []
    for path in tracked_files(root):
        rel = path.relative_to(root).as_posix()
        for pattern, label in PATH_RULES:
            if pattern.search(rel):
                findings.append(f"{rel}: {label}")
        if not path.is_file():
            continue
        data = path.read_bytes()
        for pattern, label in CONTENT_RULES:
            for match in pattern.finditer(data):
                line = data.count(b"\n", 0, match.start()) + 1
                findings.append(f"{rel}:{line}: {label}")
    return findings


def main() -> int:
    parser = argparse.ArgumentParser(description="Fail if device key material is committed.")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[2])
    args = parser.parse_args()
    findings = scan(args.root.resolve())
    for f in findings:
        print(f"secret scan: {f}", file=sys.stderr)
    if findings:
        print(f"secret scan: {len(findings)} finding(s); remove them from git.", file=sys.stderr)
        return 1
    print("secret scan: no key material found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
