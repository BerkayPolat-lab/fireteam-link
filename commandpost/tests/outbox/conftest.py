"""Isolated Phase 7 fixture. Device metadata is seeded through its owning service."""

import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import MemoryBroker, Message
from fireteam_link.bus.base import message_for
from fireteam_link.bus.topics import DOWN_RESULT, UP_COMMAND_ACK
from fireteam_link.outbox.core import Outbox
from fireteam_link.storage import connect, migrate, transaction


@dataclass
class Clock:
    now: int = 1_800_000_000_000

    def __call__(self) -> int:
        return self.now


@dataclass
class Rig:
    path: Path
    db: sqlite3.Connection
    broker: MemoryBroker
    clock: Clock
    box: Outbox

    def restart(self) -> None:
        self.db.close()
        self.db = connect(self.path, "outbox")
        self.box = Outbox(self.db, self.broker.client("outbox"), self.clock, lambda: 2**31)

    def submit(self, recipients: str | list[int] = "all", ref: str = "course-message-0001") -> Any:
        return self.box.submit(ref, "Please check in", recipients)

    def rows(self, table: str) -> list[dict[str, Any]]:
        return [dict(r) for r in self.db.execute(f"SELECT * FROM {table} ORDER BY 1")]

    def next(self) -> None:
        due = self.db.execute("SELECT min(next_attempt_at_ms) FROM deliveries").fetchone()[0]
        assert due is not None
        self.clock.now = int(due)
        self.box.tick()

    def ack(self, dev: int = 1, key_ver: int = 3, cmd_id: int = 1, result: int = 0) -> Message:
        p = {
            "schema": UP_COMMAND_ACK.schema,
            "dev_id": dev,
            "key_ver": key_ver,
            "msg_key": f"{dev}:{key_ver}:10",
            "counter": 10,
            "type": "COMMAND_ACK",
            "received_at_ms": self.clock(),
            "body": {"cmd_id": cmd_id, "result": result},
            "link": {
                "rssi_dbm_x10": -800,
                "snr_db_x4": 20,
                "hop_count": 0,
                "last_hop": dev,
                "trusted": False,
            },
        }
        return message_for(UP_COMMAND_ACK, p, None, None, dev=dev)

    def result(self, outcome: str = "sent", **changes: Any) -> Message:
        request = dict(self.broker.on("fl/v1/down/command/+")[-1].payload)
        request.pop("text")
        request.update(
            schema=DOWN_RESULT.schema,
            outcome=outcome,
            counter=1,
            tx_status=0,
            airtime_ms=57,
            completed_at_ms=self.clock(),
        )
        request.update(changes)
        return message_for(DOWN_RESULT, request, None, None, dev=request["dev_id"])

    def snapshot(self) -> str:
        return json.dumps(
            {
                t: self.rows(t)
                for t in ("messages", "deliveries", "delivery_attempts", "cmd_ids", "changes")
            },
            sort_keys=True,
        )


@pytest.fixture
def rig(tmp_path: Path) -> Iterator[Rig]:
    path = tmp_path / "outbox.db"
    migrate(path)
    ingest = connect(path, "ingest")
    with transaction(ingest):
        ingest.executemany(
            "INSERT INTO devices (dev_id, label, key_ver, enabled, updated_at_ms) "
            "VALUES (?, ?, 3, ?, 0)",
            [(1, "T1", 1), (2, "T2", 1), (3, "T3", 1), (4, "T4", 0)],
        )
    ingest.close()
    db, broker, clock = connect(path, "outbox"), MemoryBroker(), Clock()
    r = Rig(path, db, broker, clock, Outbox(db, broker.client("outbox"), clock, lambda: 2**31))
    yield r
    r.db.close()
