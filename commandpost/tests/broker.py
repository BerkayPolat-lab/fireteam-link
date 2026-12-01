"""A Mosquitto broker started from the committed configuration, for bus tests.

The broker uses `deploy/mosquitto/fireteam.conf` and `fireteam.acl` unchanged except for a free
port, a temporary password file (one throwaway password per service user), and a temporary
persistence folder. Tests that need it skip when Mosquitto is not installed, unless
`FL_REQUIRE_BROKER=1` is set, as CI does, in which case they fail.
"""

import os
import re
import shutil
import socket
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MOSQUITTO_DIR = REPO / "deploy" / "mosquitto"
SERVICES = ("ingest", "state", "outbox", "api")
_SEARCH = ("/usr/sbin", "/usr/local/sbin", "/opt/homebrew/opt/mosquitto/sbin")
_SEARCH_BIN = ("/usr/bin", "/usr/local/bin", "/opt/homebrew/opt/mosquitto/bin")


def _find(name: str, extra: tuple[str, ...]) -> str | None:
    return shutil.which(name) or shutil.which(name, path=os.pathsep.join(extra))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@dataclass(frozen=True)
class Broker:
    host: str
    port: int
    passwords: dict[str, str]  # user -> password

    def credentials(self, service: str) -> tuple[str, str]:
        user = f"fl-{service}"
        return user, self.passwords[user]


def require_broker() -> tuple[str, str]:
    mosquitto = _find("mosquitto", _SEARCH)
    passwd = _find("mosquitto_passwd", _SEARCH_BIN)
    if mosquitto and passwd:
        return mosquitto, passwd
    if os.environ.get("FL_REQUIRE_BROKER") == "1":
        pytest.fail("Mosquitto is required (FL_REQUIRE_BROKER=1) but not installed")
    pytest.skip("Mosquitto is not installed")


@contextmanager
def run_broker(tmp: Path) -> Iterator[Broker]:
    mosquitto, passwd = require_broker()
    port = _free_port()
    passwords = {f"fl-{s}": f"test-only-{s}-{port}" for s in SERVICES}
    passwd_file = tmp / "fireteam.passwd"
    for i, (user, password) in enumerate(passwords.items()):
        args = [passwd, "-b", *(["-c"] if i == 0 else []), str(passwd_file), user, password]
        subprocess.run(args, check=True, capture_output=True)
    passwd_file.chmod(0o600)
    (tmp / "persist").mkdir()
    conf = (MOSQUITTO_DIR / "fireteam.conf").read_text()
    conf = re.sub(r"^listener 1883 127\.0\.0\.1$", f"listener {port} 127.0.0.1", conf, flags=re.M)
    conf = re.sub(r"^password_file .*$", f"password_file {passwd_file}", conf, flags=re.M)
    conf = re.sub(r"^acl_file .*$", f"acl_file {MOSQUITTO_DIR / 'fireteam.acl'}", conf, flags=re.M)
    conf = re.sub(
        r"^persistence_location .*$", f"persistence_location {tmp / 'persist'}/", conf, flags=re.M
    )
    assert f"listener {port}" in conf
    assert str(passwd_file) in conf
    conf_file = tmp / "mosquitto.conf"
    conf_file.write_text(conf)
    log_file = (tmp / "mosquitto.log").open("w")
    proc = subprocess.Popen([mosquitto, "-c", str(conf_file)], stdout=log_file, stderr=log_file)
    try:
        deadline = time.monotonic() + 10
        while True:
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                if proc.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(
                        "Mosquitto did not start:\n" + (tmp / "mosquitto.log").read_text()
                    ) from None
                time.sleep(0.05)
        yield Broker("127.0.0.1", port, passwords)
    finally:
        proc.terminate()
        proc.wait(timeout=5)
        log_file.close()
