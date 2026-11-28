"""The CI guards from the security milestones: secret scan and encryption-off check."""

import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
SECRET_SCAN = REPO / "tools/ci/secret_scan.py"
FLASH_CHECK = REPO / "tools/ci/check_flash_encryption_off.py"
FAKE_KEY = "00112233445566778899aabbccddeeff"
# Built at runtime so this file does not itself trip the scan it tests.
PEM_HEADER = "-----BEGIN " + "PRIVATE KEY-----\n"


def _run(script: Path, root: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), "--root", str(root)], capture_output=True, text=True
    )


@pytest.mark.phase1
@pytest.mark.req("P1-R06")
@pytest.mark.decision("0007")
def test_repository_has_no_committed_key_material() -> None:
    result = _run(SECRET_SCAN, REPO)
    assert result.returncode == 0, result.stderr


@pytest.mark.phase1
@pytest.mark.req("P1-R06")
@pytest.mark.decision("0007")
@pytest.mark.parametrize(
    ("path", "content"),
    [
        ("deploy/provisioning/keys/tracker-02.csv", "key,type,encoding,value\n"),
        ("tracker-02-keys.bin", "\x00"),
        ("etc/fireteam.keystore", "{}"),
        ("notes/devices.csv", f"aes_key,data,hex2bin,{FAKE_KEY}\n"),
        ("backup/keys.json", f'[{{"dev_id": 2, "aes_key": "{FAKE_KEY}"}}]'),
        ("deploy/mosquitto/fireteam.passwd", "fl-ingest:$7$hash"),
        ("deploy/api.toml", "passphrase_hash = 'x'"),
        ("ops/id.pem", PEM_HEADER),
    ],
)
def test_secret_scan_catches_provisioning_formats(tmp_path: Path, path: str, content: str) -> None:
    target = tmp_path / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content)
    result = _run(SECRET_SCAN, tmp_path)
    assert result.returncode == 1
    assert path in result.stderr


@pytest.mark.phase1
@pytest.mark.req("P1-R06")
@pytest.mark.decision("0007")
def test_secret_scan_ignores_test_only_keys_and_placeholders(tmp_path: Path) -> None:
    (tmp_path / "vectors.json").write_text(f'{{"key_hex": "{FAKE_KEY}"}}')
    (tmp_path / "README.md").write_text("aes_key,data,hex2bin,<32 hex characters>\n")
    assert _run(SECRET_SCAN, tmp_path).returncode == 0


@pytest.mark.phase1
@pytest.mark.req("P1-R07")
@pytest.mark.decision("0007")
def test_development_builds_keep_encryption_off() -> None:
    result = _run(FLASH_CHECK, REPO)
    assert result.returncode == 0, result.stderr
    assert "configuration files" in result.stdout


@pytest.mark.phase1
@pytest.mark.req("P1-R07")
@pytest.mark.decision("0007")
@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("sdkconfig.defaults", "CONFIG_SECURE_FLASH_ENC_ENABLED=y\n"),
        ("sdkconfig", "CONFIG_NVS_ENCRYPTION=y\n"),
        ("sdkconfig.defaults", "CONFIG_SECURE_BOOT=y\n"),
        ("partitions.csv", "nvs, data, nvs, , 0x6000, encrypted\n"),
    ],
)
def test_encryption_check_fails_on_enabled_options(tmp_path: Path, name: str, content: str) -> None:
    project = tmp_path / "firmware/tracker"
    project.mkdir(parents=True)
    (project / name).write_text(content)
    result = _run(FLASH_CHECK, tmp_path)
    assert result.returncode == 1
    assert "firmware/tracker/" + name in result.stderr


@pytest.mark.phase1
@pytest.mark.req("P1-R07")
@pytest.mark.decision("0007")
def test_encryption_check_allows_the_field_build_only(tmp_path: Path) -> None:
    project = tmp_path / "firmware/tracker"
    project.mkdir(parents=True)
    (project / "sdkconfig.defaults.field").write_text("CONFIG_SECURE_FLASH_ENC_ENABLED=y\n")
    (project / "sdkconfig.defaults").write_text("# CONFIG_SECURE_FLASH_ENC_ENABLED is not set\n")
    assert _run(FLASH_CHECK, tmp_path).returncode == 0


I2C_CHECK = REPO / "tools/ci/check_tracker_i2c.sh"
FIELD_CHECK = REPO / "tools/ci/check_field_build.sh"


def _run_symbol_check(
    tmp_path: Path, script: Path, symbols: str, nm_exit: int = 0
) -> subprocess.CompletedProcess[str]:
    """Run a build guard against a controlled nm result."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    nm = bin_dir / "xtensa-esp32s3-elf-nm"
    nm.write_text(f'#!/bin/sh\ncat "$1.symbols" || exit 1\nexit {nm_exit}\n')
    nm.chmod(0o755)
    elf = tmp_path / "fireteam_tracker.elf"
    elf.write_bytes(b"\x7fELF")
    elf.with_suffix(".elf.symbols").write_text(symbols)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin"}
    return subprocess.run(
        ["bash", str(script), str(elf)], cwd=REPO, capture_output=True, text=True, env=env
    )


@pytest.mark.phase1
@pytest.mark.req("P1-R05")
@pytest.mark.decision("0006")
@pytest.mark.parametrize(
    ("symbols", "code"),
    [
        ("42000100 T i2c_driver_install\n42000200 W i2c_acquire_bus_handle\n", 0),
        ("         U i2c_acquire_bus_handle\n", 0),
        ("42000100 T i2c_driver_install\n42000300 T i2c_acquire_bus_handle\n", 1),
        ("42000300 t i2c_acquire_bus_handle\n", 1),
    ],
    ids=["legacy_only_weak_ref", "undefined_ref", "new_driver_linked", "new_driver_local"],
)
def test_tracker_i2c_guard(tmp_path: Path, symbols: str, code: int) -> None:
    result = _run_symbol_check(tmp_path, I2C_CHECK, symbols)
    assert result.returncode == code, result.stdout + result.stderr


@pytest.mark.phase1
@pytest.mark.req("P1-R05")
@pytest.mark.decision("0006")
def test_tracker_i2c_guard_needs_a_built_image(tmp_path: Path) -> None:
    result = subprocess.run(
        ["bash", str(I2C_CHECK), str(tmp_path / "missing.elf")], capture_output=True, text=True
    )
    assert result.returncode == 2


@pytest.mark.parametrize("script", [I2C_CHECK, FIELD_CHECK], ids=["i2c", "field"])
@pytest.mark.parametrize(("symbols", "nm_exit"), [("", 0), ("42000000 T app_main\n", 1)])
def test_symbol_check_requires_a_readable_table(
    tmp_path: Path, script: Path, symbols: str, nm_exit: int
) -> None:
    result = _run_symbol_check(tmp_path, script, symbols, nm_exit)
    assert result.returncode == 2
    assert "symbol table" in result.stderr


@pytest.mark.parametrize(
    ("script", "symbol"), [(I2C_CHECK, "i2c_acquire_bus_handle"), (FIELD_CHECK, "console_start")]
)
def test_symbol_check_detects_match_in_large_image(
    tmp_path: Path, script: Path, symbol: str
) -> None:
    symbols = f"42000000 T {symbol}\n" + "42000004 t other_function\n" * 20000
    result = _run_symbol_check(tmp_path, script, symbols)
    assert result.returncode == 1
