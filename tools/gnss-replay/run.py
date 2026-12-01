"""Run the real services and an isolated fake LoRa gateway for the civilian course demo."""

import argparse
import contextlib
import dataclasses
import json
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections.abc import Iterator
from pathlib import Path

from fireteam_link.api.auth import Credential
from fireteam_link.bus import Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK
from fireteam_link.fake_tracker import FakeGateway, FakeTracker, test_key
from fireteam_link.fake_tracker.replay import read_track
from fireteam_link.fake_tracker.tracker import Fix
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.protocol.constants import MsgType
from fireteam_link.storage import connect, migrate, now_ms

ROOT = Path(__file__).resolve().parents[2]
STOP = threading.Event()


def open_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for_http(port: int) -> None:
    deadline = time.monotonic() + 12
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/v1/health", timeout=0.25):
                return
        except OSError:
            time.sleep(0.05)
    raise RuntimeError("API startup timed out")


@contextlib.contextmanager
def processes() -> Iterator[list[subprocess.Popen[bytes]]]:
    children: list[subprocess.Popen[bytes]] = []
    try:
        yield children
    finally:
        for process in reversed(children):
            if process.poll() is None:
                process.terminate()
        for process in children:
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def executable(name: str) -> str:
    found = shutil.which(name) or shutil.which(
        name, path="/usr/sbin:/opt/homebrew/opt/mosquitto/sbin"
    )
    if not found:
        raise ValueError(f"install {name} and place it on PATH")
    return found


def start_broker(
    folder: Path, children: list[subprocess.Popen[bytes]]
) -> tuple[int, dict[str, Path]]:
    port = open_port()
    private: dict[str, Path] = {}
    # Use the repository's ACL and a dedicated loopback-only broker, even on an already-running Pi.
    passwords = folder / "mqtt.passwd"
    for index, service in enumerate(("api", "state", "outbox", "ingest")):
        password_file = folder / f"mqtt-{service}.secret"
        private[service] = password_file
        password = secrets.token_urlsafe(24)
        password_file.write_text(password + "\n")
        password_file.chmod(0o600)
        subprocess.run(
            [
                executable("mosquitto_passwd"),
                "-b",
                *(["-c"] if index == 0 else []),
                str(passwords),
                f"fl-{service}",
                password,
            ],
            check=True,
            capture_output=True,
        )
    config = folder / "mosquitto.conf"
    config.write_text(
        f"listener {port} 127.0.0.1\nallow_anonymous false\npassword_file {passwords}\n"
        f"acl_file {ROOT / 'deploy/mosquitto/fireteam.acl'}\npersistence false\n"
    )
    children.append(
        subprocess.Popen(
            [executable("mosquitto"), "-c", str(config)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    )
    return port, private


class DemoRadio:
    """Serialize fake radio frames through ingest and route all authenticated replies back."""

    def __init__(self, db: Path, settings: MqttSettings) -> None:
        self.bus = MqttBus("ingest", settings)
        self.db = connect(db, "ingest")
        self.lock = threading.RLock()
        self.gateway = FakeGateway()
        self.trackers = [
            self.gateway.add(FakeTracker(i, net_id=1), via_relay=1 if i == 3 else None)
            for i in (1, 2, 3)
        ]
        devices = [
            {
                "dev_id": i,
                "label": f"Tracker {i}",
                "key_ver": 1,
                "aes_key": test_key(i).hex(),
                "enabled": True,
            }
            for i in (1, 2, 3)
        ]
        self.outgoing = bytearray()
        self.ingest = Ingest(
            self.db, parse_keystore(devices), 1, self.bus, self.outgoing.extend, now_ms
        )
        self.bus.subscribe(DOWN_COMMAND, self.command)
        self.bus.subscribe(DOWN_EVENT_ACK, self.event_ack)
        self.bus.start()

    def pump(self) -> None:
        while self.outgoing:
            outgoing = bytes(self.outgoing)
            self.outgoing.clear()
            reply = self.gateway.feed(outgoing)
            for packet in self.gateway.take_replies():
                reply += self.gateway.uplink(packet)
            self.ingest.feed(reply)

    def command(self, message: Message) -> None:
        with self.lock:
            self.ingest.on_command_request(message)
            self.pump()

    def event_ack(self, message: Message) -> None:
        with self.lock:
            self.ingest.on_event_ack_request(message)
            self.pump()

    def send(self, packet: bytes) -> None:
        with self.lock:
            self.ingest.feed(self.gateway.uplink(packet))
            self.pump()

    def close(self) -> None:
        self.bus.stop()
        self.db.close()


def serve(args: argparse.Namespace, folder: Path, track: list[Fix]) -> None:
    db, operator, tiles = folder / "demo.db", folder / "api.toml", folder / "tiles"
    migrate(db)
    operator.write_text(Credential.create(args.passphrase).toml())
    operator.chmod(0o600)
    tiles.mkdir()
    shutil.copyfile(ROOT / "deploy/basemap/sample/sample.pmtiles", tiles / "basemap.pmtiles")
    with processes() as children:
        port, passwords = start_broker(folder, children)

        def launch(service: str, extras: list[str] | None = None) -> subprocess.Popen[bytes]:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    f"fireteam_link.{service}",
                    "--db",
                    str(db),
                    "--mqtt-port",
                    str(port),
                    "--mqtt-user",
                    f"fl-{service}",
                    "--mqtt-password-file",
                    str(passwords[service]),
                    *(extras or []),
                ]
            )
            children.append(process)
            return process

        launch("state")
        launch("outbox")
        api_args = [
            "--operator-config",
            str(operator),
            "--origin",
            f"http://127.0.0.1:{args.port}",
            "--port",
            str(args.port),
            "--tiles",
            str(tiles),
            "--dashboard",
            str(args.dashboard),
        ]
        api = launch("api", api_args)
        wait_for_http(args.port)
        if args.api_pid:
            args.api_pid.write_text(str(api.pid))
        radio = DemoRadio(
            db,
            MqttSettings(
                port=port, username="fl-ingest", password=passwords["ingest"].read_text().strip()
            ),
        )
        try:
            deadline = time.monotonic() + 10
            while not radio.bus._client.is_connected():
                if time.monotonic() >= deadline:
                    raise RuntimeError("fake ingest could not connect to Mosquitto")
                time.sleep(0.05)
            radio.ingest.feed(radio.gateway.hello())
            # Wait for the real state worker to subscribe before sending non-retained samples.
            while time.monotonic() < deadline:
                with urllib.request.urlopen(
                    f"http://127.0.0.1:{args.port}/api/v1/health", timeout=1
                ) as response:
                    if json.load(response)["services"]["state"]:
                        break
                time.sleep(0.05)
            else:
                raise RuntimeError("state was unavailable")
            if args.rebase:
                shift = now_ms() // 1000 - track[-1].fix_time - 2
                track = [
                    dataclasses.replace(point, fix_time=point.fix_time + shift) for point in track
                ]
            for _ in range(args.repeat):
                for point in track:
                    for tracker in radio.trackers:
                        offset = 1000 * (tracker.dev_id - 1) if args.offset_trackers else 0
                        radio.send(
                            tracker.status(
                                dataclasses.replace(point, lat_e7=point.lat_e7 + offset),
                                moving=True,
                            )
                        )
            if args.demo_alerts:
                first, second, _third = radio.trackers
                radio.send(first.sos())
                radio.send(second.man_down())
                deadline = time.monotonic() + 5
                while not (
                    first.events[MsgType.SOS].acked and second.events[MsgType.MAN_DOWN].acked
                ):
                    if time.monotonic() >= deadline:
                        raise RuntimeError("demo urgent acknowledgments did not arrive")
                    STOP.wait(0.05)
            while not STOP.wait(0.5):
                if api.poll() is not None:
                    if not args.api_pid:
                        raise RuntimeError("API process stopped")
                    api = launch("api", api_args)
                    args.api_pid.write_text(str(api.pid))
                    wait_for_http(args.port)
        finally:
            radio.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--track", type=Path, default=Path(__file__).with_name("sample.json"))
    parser.add_argument("--dashboard", type=Path, default=ROOT / "dashboard/dist")
    parser.add_argument("--port", type=int, default=4180)
    parser.add_argument("--repeat", type=int, default=2, choices=range(1, 11))
    parser.add_argument(
        "--rebase", action="store_true", help="shift the end of the recording to now"
    )
    parser.add_argument(
        "--offset-trackers", action="store_true", help="visually separate synthetic trackers"
    )
    parser.add_argument(
        "--api-pid", type=Path, help="test-only PID file; relaunch the API after shutdown"
    )
    parser.add_argument("--demo-alerts", action="store_true", help="exercise fake SOS and man-down")
    args = parser.parse_args()
    args.passphrase = os.environ.get("FL_DEMO_PASSPHRASE", "local-course-demo")
    points = read_track(args.track)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_args: STOP.set())
    with tempfile.TemporaryDirectory(prefix="fl-demo-") as directory:
        serve(args, Path(directory), points)


if __name__ == "__main__":
    main()
