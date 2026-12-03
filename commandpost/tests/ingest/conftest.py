"""Fixtures for the Phase 5 ingest tests: a migrated temporary database, a keystore with the
test vectors' trackers, an in-memory broker, a fake clock, and a fake gateway wired to ingest."""

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from fireteam_link.bus import MemoryBroker, Message
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK
from fireteam_link.fake_tracker import FakeGateway, FakeTracker, test_key
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import Keystore, parse_keystore
from fireteam_link.storage import connect, migrate, transaction

REPO = Path(__file__).resolve().parents[3]
MQTT = REPO / "protocol" / "mqtt"
VECTORS = REPO / "protocol" / "test-vectors"

# The packet vectors' Pi keystore enables trackers 2 and 3; tracker 1 and 253 are added so the
# minimum and maximum vectors authenticate too. key_ver 3 matches the MQTT examples.
KEY_VER = 3
ENABLED = (1, 2, 3, 253)
START_MS = 1_794_787_200_000


def keystore_json(enabled: tuple[int, ...] = ENABLED, disabled: tuple[int, ...] = ()) -> Any:
    return [
        {
            "dev_id": d,
            "label": f"T{d}",
            "key_ver": KEY_VER,
            "aes_key": test_key(d).hex(),
            "enabled": d not in disabled,
        }
        for d in (*enabled, *disabled)
    ]


def load_schemas() -> dict[str, Draft202012Validator]:
    validators: dict[str, Draft202012Validator] = {}
    for path in MQTT.glob("*.schema.json"):
        # fl.up.status.v1.schema.json validates payloads whose schema is "fl.up.status/1".
        stem = path.name.removesuffix(".schema.json")
        name = stem.rsplit(".v", 1)[0] + "/" + stem.rsplit(".v", 1)[1]
        validators[name] = Draft202012Validator(json.loads(path.read_text()))
    return validators


SCHEMAS = load_schemas()


def assert_valid(message: Message) -> None:
    name = message.payload["schema"]
    errors = [e.message for e in SCHEMAS[name].iter_errors(message.payload)]
    assert errors == [], (message.topic, errors)


@dataclass
class Clock:
    now: int = START_MS

    def __call__(self) -> int:
        return self.now

    def advance(self, ms: int) -> None:
        self.now += ms


@dataclass
class Rig:
    """Ingest connected to a fake gateway through an in-memory serial line."""

    db: sqlite3.Connection
    db_path: Path
    broker: MemoryBroker
    clock: Clock
    gateway: FakeGateway
    keystore: Keystore
    ingest: Ingest = field(init=False)
    to_gateway: bytearray = field(default_factory=bytearray)
    monotonic: Clock = field(default_factory=Clock)

    def __post_init__(self) -> None:
        self.ingest = self.make_ingest()

    def make_ingest(self) -> Ingest:
        bus = self.broker.client("ingest")
        ingest = Ingest(
            self.db, self.keystore, 1, bus, self.to_gateway.extend, self.clock, self.monotonic
        )
        bus.subscribe(DOWN_EVENT_ACK, ingest.on_event_ack_request)
        bus.subscribe(DOWN_COMMAND, ingest.on_command_request)
        return ingest

    def restart(self) -> None:
        """A new ingest process on the same database (state in memory is lost)."""
        self.broker._subs = [s for s in self.broker._subs if s[0] != "ingest"]
        self.db.close()
        self.db = connect(self.db_path, "ingest")
        self.to_gateway.clear()
        self.ingest = self.make_ingest()

    def connect_link(self) -> None:
        """Opens the serial link: HELLO_REQ out, HELLO back."""
        self.ingest.link_up()
        self.pump()

    def pump(self) -> None:
        """Delivers bytes both ways until nothing is pending, including tracker replies."""
        for _ in range(100):
            if not self.to_gateway and not self.gateway.replies:
                return
            data = bytes(self.to_gateway)
            self.to_gateway.clear()
            answer = self.gateway.feed(data)
            for reply in self.gateway.take_replies():
                answer += self.gateway.uplink(reply)
            self.ingest.feed(answer)
        raise AssertionError("the link did not settle")

    def send(self, packet: bytes, **kw: Any) -> None:
        self.ingest.feed(self.gateway.uplink(packet, **kw))
        self.pump()

    def tracker(self, dev_id: int, via_relay: int | None = None) -> FakeTracker:
        return self.gateway.add(FakeTracker(dev_id, KEY_VER), via_relay)

    def published(self, topic_filter: str) -> list[Message]:
        return self.broker.on(topic_filter)

    def count(self, table: str, where: str = "1", *args: object) -> int:
        return int(
            self.db.execute(f"SELECT count(*) FROM {table} WHERE {where}", args).fetchone()[0]
        )


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    path = tmp_path / "fireteam.db"
    migrate(path)
    return path


@pytest.fixture
def rig(db_path: Path) -> Iterator[Rig]:
    db = connect(db_path, "ingest")
    r = Rig(db, db_path, MemoryBroker(), Clock(), FakeGateway(), parse_keystore(keystore_json()))
    yield r
    r.db.close()


@pytest.fixture
def linked(rig: Rig) -> Rig:
    rig.connect_link()
    return rig


def seed_urgent_event(
    db_path: Path, dev_id: int, event_id: int, event_type: str, key_ver: int = KEY_VER
) -> None:
    """Writes the `urgent_events` row the state service would commit (Phase 6)."""
    db = connect(db_path, "state")
    try:
        with transaction(db):
            db.execute(
                "INSERT INTO urgent_events (dev_id, key_ver, event_id, event_type, "
                "first_received_at_ms, last_received_at_ms, first_counter, last_counter, "
                "fix_time, lat_e7, lon_e7) VALUES (?, ?, ?, ?, 0, 0, 1, 1, 0, 0, 0)",
                (dev_id, key_ver, event_id, event_type),
            )
    finally:
        db.close()


def seed_delivery(
    db_path: Path,
    delivery_id: int,
    dev_id: int,
    cmd_id: int,
    text: str,
    status: str = "pending",
    key_ver: int = KEY_VER,
) -> None:
    """Writes the `messages` and `deliveries` rows the outbox would commit (Phase 7)."""
    db = connect(db_path, "outbox")
    try:
        with transaction(db):
            db.execute(
                "INSERT INTO messages (message_id, client_ref, text, recipients, created_at_ms) "
                "VALUES (?, ?, ?, ?, 0)",
                (delivery_id, f"ref-{delivery_id:08d}", text, json.dumps([dev_id])),
            )
            db.execute(
                "INSERT INTO deliveries (delivery_id, message_id, dev_id, key_ver, cmd_id, "
                "status) VALUES (?, ?, ?, ?, ?, ?)",
                (delivery_id, delivery_id, dev_id, key_ver, cmd_id, status),
            )
    finally:
        db.close()
