"""Phase 8 HTTP fixtures with real SQLite owners and a bus double."""

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jsonschema import Draft202012Validator

from fireteam_link.api.app import ApiConfig, create_app
from fireteam_link.api.auth import Credential
from fireteam_link.bus import MemoryBroker
from fireteam_link.bus.topics import RPC_OUTBOX_SUBMIT
from fireteam_link.outbox.core import Outbox
from fireteam_link.storage import connect, migrate, record_change, transaction, views

REPO = Path(__file__).resolve().parents[3]
CONTRACT: dict[str, Any] = yaml.safe_load((REPO / "protocol/api/openapi.yaml").read_text())
LIVE = Draft202012Validator(json.loads((REPO / "protocol/api/live.schema.json").read_text()))
ORIGIN = "http://testserver"
PASSPHRASE = "test-only-course-operator"
HEADERS = {"Origin": ORIGIN, "Content-Type": "application/json"}


def validate(name: str, value: Any) -> None:
    Draft202012Validator(
        {"$ref": f"#/components/schemas/{name}", "components": CONTRACT["components"]}
    ).validate(value)


@dataclass
class Clock:
    now: int = 1_800_000_000_000

    def __call__(self) -> int:
        return self.now


@dataclass
class Rig:
    path: Path
    client: TestClient
    broker: MemoryBroker
    clock: Clock
    outbox: Outbox

    @property
    def app(self) -> FastAPI:
        return cast(FastAPI, self.client.app)

    def login(self) -> None:
        response = self.client.post(
            "/api/v1/session", json={"passphrase": PASSPHRASE}, headers=HEADERS
        )
        assert response.status_code == 204

    def owner(self, name: str) -> sqlite3.Connection:
        return connect(self.path, name)

    def tracker(self, dev: int = 1, lat: int = 405000000, fix: bool = True) -> int:
        db = self.owner("state")
        try:
            with transaction(db):
                db.execute(
                    "INSERT INTO trackers "
                    "(dev_id, key_ver, last_seen_at_ms, last_counter, battery_mv, "
                    "flags, moving, fix_time, lat_e7, lon_e7, speed_cms, hdop_x10, sats) "
                    "VALUES (?, 3, ?, 1, 4012, ?, 1, ?, ?, -740000000, 140, 9, 11) "
                    "ON CONFLICT (dev_id) DO UPDATE SET lat_e7 = excluded.lat_e7",
                    (dev, self.clock(), 3 if fix else 2, self.clock() // 1000 - 1, lat),
                )
                row = db.execute("SELECT * FROM trackers WHERE dev_id = ?", (dev,)).fetchone()
                seq = record_change(
                    db, "tracker", str(dev), "upsert", views.tracker(row), self.clock()
                )
            return seq
        finally:
            db.close()


@pytest.fixture(scope="session")
def credential() -> Credential:
    return Credential.create(PASSPHRASE)


@pytest.fixture
def rig(tmp_path: Path, credential: Credential) -> Iterator[Rig]:
    path = tmp_path / "api.db"
    migrate(path)
    db = connect(path, "ingest")
    db.executemany("INSERT INTO devices VALUES (?, ?, 3, 1, 0)", [(1, "T1"), (2, "T2"), (3, "T3")])
    db.close()
    broker, clock = MemoryBroker(), Clock()
    outbox_db = connect(path, "outbox")
    outbox = Outbox(outbox_db, broker.client("outbox"), clock, lambda: 2**31)
    outbox.bus.subscribe(RPC_OUTBOX_SUBMIT, outbox.on_submit)
    config = ApiConfig(
        path,
        credential,
        (ORIGIN,),
        tiles=tmp_path,
        poll_s=0.01,
        heartbeat_s=0.05,
        rpc_timeout_s=0.08,
    )
    with TestClient(create_app(config, broker.client("api"), clock)) as client:
        yield Rig(path, client, broker, clock, outbox)
    outbox_db.close()
