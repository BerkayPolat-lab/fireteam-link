"""The isolated Phase 6 rig: the state service fed through a bus double, with no ingest or broker.

`StateRig` holds a migrated temporary database, a fake clock, an in-memory broker, and the state
service subscribed the way `python -m fireteam_link.state` subscribes. Its ingest double does
what the Phase 5 ingest does for one authenticated uplink: it commits the `packets` row and then
publishes the schema-valid `fl.up.status/1` or `fl.up.urgent/1` message. Geofences are written
through the API store and announced on `fl/v1/notify/geofences`, as the API does.
"""

import json
import sqlite3
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from fireteam_link.api.core import ApiStore
from fireteam_link.api.models import GeofenceIn
from fireteam_link.bus import MemoryBroker, Message
from fireteam_link.bus.base import Payload
from fireteam_link.bus.topics import (
    DOWN_EVENT_ACK,
    NOTIFY_COMMIT,
    NOTIFY_GEOFENCES,
    UP_STATUS,
    UP_URGENT,
)
from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.state.core import State
from fireteam_link.storage import connect, transaction
from fireteam_link.storage.ownership import OWNERS
from tests.ingest.conftest import KEY_VER, START_MS, Clock, assert_valid

__all__ = ["KEY_VER", "START_MS", "Clock", "StateRig", "rectangle", "state_tables", "uplink"]

STATE_TABLES = tuple(sorted(OWNERS["state"]))
NO_FLAGS = StatusFlag(0)

type Ring = list[tuple[float, float]]


def rectangle(west: float, south: float, east: float, north: float) -> Ring:
    """A closed counter-clockwise ring in GeoJSON `[lon, lat]` order."""
    return [(west, south), (east, south), (east, north), (west, north), (west, south)]


def uplink(
    kind: MsgType,
    dev: int,
    counter: int,
    received_at_ms: int,
    body: dict[str, int],
    *,
    key_ver: int = KEY_VER,
    hop_count: int = 0,
) -> Payload:
    """The payload the Phase 5 ingest publishes for one authenticated uplink (decision 0014)."""
    spec = UP_STATUS if kind is MsgType.STATUS else UP_URGENT
    return {
        "schema": spec.schema,
        "msg_key": f"{dev}:{key_ver}:{counter}",
        "dev_id": dev,
        "key_ver": key_ver,
        "counter": counter,
        "type": kind.name,
        "received_at_ms": received_at_ms,
        "link": {
            "rssi_dbm_x10": -874,
            "snr_db_x4": 29,
            "hop_count": hop_count,
            "last_hop": dev if hop_count == 0 else 1,
            "trusted": False,
        },
        "body": body,
    }


def status_body(fix: Fix | None, flags: StatusFlag, battery_mv: int) -> dict[str, int]:
    """A `STATUS` body: `FIX_VALID` is set exactly when the body carries a fix (spec 2)."""
    if fix is None:
        flags &= ~StatusFlag.FIX_VALID
        values = (0, 0, 0, 0, 0xFF, 0)
    else:
        flags |= StatusFlag.FIX_VALID
        values = (fix.fix_time, fix.lat_e7, fix.lon_e7, fix.speed_cms, fix.hdop_x10, fix.sats)
    names = ("fix_time", "lat_e7", "lon_e7", "speed_cms", "hdop_x10", "sats")
    return {**dict(zip(names, values, strict=True)), "battery_mv": battery_mv, "flags": int(flags)}


def urgent_body(
    event_id: int, fix: Fix | None, flags: StatusFlag, attempt: int = 1
) -> dict[str, int]:
    """An `SOS` or `MAN_DOWN` body carrying the last valid fix, or none (`fix_time` 0)."""
    return {
        "event_id": event_id,
        "attempt": attempt,
        "fix_time": fix.fix_time if fix else 0,
        "lat_e7": fix.lat_e7 if fix else 0,
        "lon_e7": fix.lon_e7 if fix else 0,
        "flags": int(flags),
    }


def state_tables(
    db: sqlite3.Connection, *, changes: bool = True
) -> dict[str, list[tuple[Any, ...]]]:
    """Every row of the tables the state service owns, and the change log, in a fixed order."""
    tables = [*STATE_TABLES, *(["changes"] if changes else [])]
    return {t: [tuple(r) for r in db.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}


class StateRig:
    """The state service with a fake clock, a bus double, and an ingest double."""

    def __init__(
        self,
        db_path: Path,
        devices: Iterable[int] = (1, 2, 3),
        monotonic: Callable[[], int] | None = None,
    ) -> None:
        self.db_path = db_path
        self.clock = Clock()
        self.monotonic = monotonic  # None: the fake clock also measures intervals
        self.broker = MemoryBroker()
        self.ingest_db = connect(db_path, "ingest")
        self.api_db = connect(db_path, "api")
        self.api = ApiStore(self.api_db, self.clock)
        self.ingest_bus = self.broker.client("ingest")
        self.api_bus = self.broker.client("api")
        self.ack_requests: list[Message] = []
        self.ingest_bus.subscribe(DOWN_EVENT_ACK, self.ack_requests.append)
        self.counters: dict[int, int] = {}
        with transaction(self.ingest_db):
            for dev in devices:
                self.ingest_db.execute(
                    "INSERT INTO devices (dev_id, label, key_ver, enabled, updated_at_ms) "
                    "VALUES (?, ?, ?, 1, ?)",
                    (dev, f"T{dev}", KEY_VER, self.clock()),
                )
        self.db = connect(db_path, "state")
        self.state = self._subscribe(self._new_state(State))

    def _subscribe(self, state: State) -> State:
        """The subscriptions of `fireteam_link.state.__main__`."""
        state.bus.subscribe(UP_STATUS, state.uplink)
        state.bus.subscribe(UP_URGENT, state.uplink)
        state.bus.subscribe(NOTIFY_GEOFENCES, lambda _message: state.geofences())
        return state

    def restart(self, state_class: type[State] = State) -> State:
        """A new state process on the same database: memory and subscriptions are lost."""
        self.broker._subs = [s for s in self.broker._subs if s[0] != "state"]
        self.db.close()
        self.db = connect(self.db_path, "state")
        self.state = self._subscribe(self._new_state(state_class))
        return self.state

    def _new_state(self, state_class: type[State]) -> State:
        return state_class(self.db, self.broker.client("state"), self.clock, self.monotonic)

    def close(self) -> None:
        for db in (self.db, self.ingest_db, self.api_db):
            db.close()

    # Ingest double ----------------------------------------------------------------------------

    def next_counter(self, dev: int) -> int:
        self.counters[dev] = self.counters.get(dev, 0) + 1
        return self.counters[dev]

    def commit_packet(self, payload: Payload) -> None:
        """The `packets` row ingest commits before publishing (spec 3.4, step 7)."""
        link = payload["link"]
        with transaction(self.ingest_db):
            self.ingest_db.execute(
                "INSERT INTO packets (msg_key, dev_id, key_ver, counter, type, received_at_ms, "
                "rssi_dbm_x10, snr_db_x4, freq_err_hz, gw_uptime_ms, hop_count, last_hop) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?)",
                (
                    payload["msg_key"],
                    payload["dev_id"],
                    payload["key_ver"],
                    payload["counter"],
                    payload["type"],
                    payload["received_at_ms"],
                    link["rssi_dbm_x10"],
                    link["snr_db_x4"],
                    link["hop_count"],
                    link["last_hop"],
                ),
            )

    def publish(self, payload: Payload, *, commit: bool = True) -> Payload:
        """Ingest's step 7: commit the packet, then publish the message to the state service."""
        spec = UP_STATUS if payload["type"] == "STATUS" else UP_URGENT
        assert_valid(Message(spec.topic(dev=payload["dev_id"]), payload, 1, False))
        if commit:
            self.commit_packet(payload)
        self.ingest_bus.publish(spec, payload, dev=payload["dev_id"])
        return payload

    def redeliver(self, payload: Payload) -> None:
        """The broker delivers a message again (QoS 1 allows duplicates, decision 0014)."""
        spec = UP_STATUS if payload["type"] == "STATUS" else UP_URGENT
        self.ingest_bus.publish(spec, payload, dev=payload["dev_id"])

    def status(
        self,
        dev: int,
        fix: Fix | None = None,
        *,
        moving: bool = False,
        flags: StatusFlag = NO_FLAGS,
        battery_mv: int = 3900,
        counter: int | None = None,
        hop_count: int = 0,
        key_ver: int = KEY_VER,
    ) -> Payload:
        """Sends one authenticated `STATUS` received now."""
        flags = flags | (StatusFlag.MOVING if moving else NO_FLAGS)
        return self.publish(
            uplink(
                MsgType.STATUS,
                dev,
                counter if counter is not None else self.next_counter(dev),
                self.clock(),
                status_body(fix, flags, battery_mv),
                key_ver=key_ver,
                hop_count=hop_count,
            )
        )

    def urgent(
        self,
        dev: int,
        kind: MsgType,
        event_id: int,
        fix: Fix | None = None,
        *,
        flags: StatusFlag | None = None,
        counter: int | None = None,
        attempt: int = 1,
        hop_count: int = 0,
        key_ver: int = KEY_VER,
    ) -> Payload:
        """Sends one authenticated copy of an `SOS` or `MAN_DOWN` received now."""
        if flags is None:
            flags = StatusFlag.SOS_ACTIVE if kind is MsgType.SOS else StatusFlag.MAN_DOWN_ACTIVE
        return self.publish(
            uplink(
                kind,
                dev,
                counter if counter is not None else self.next_counter(dev),
                self.clock(),
                urgent_body(event_id, fix, flags, attempt),
                key_ver=key_ver,
                hop_count=hop_count,
            )
        )

    # API double ------------------------------------------------------------------------------

    def fence(self, ring: Ring, ident: int | None = None, name: str = "Zone") -> int:
        """Creates or replaces a geofence and announces it, as `PUT /api/v1/geofences` does."""
        body = GeofenceIn.model_validate(
            {"name": name, "polygon": {"type": "Polygon", "coordinates": [[list(c) for c in ring]]}}
        )
        value, _seq = self.api.fence(body, ident)
        self._announce(value["geofence_id"], value["version"], "upsert")
        return int(value["geofence_id"])

    def delete_fence(self, ident: int) -> None:
        self.api.fence(None, ident)
        version = self.api_db.execute(
            "SELECT version FROM geofences WHERE geofence_id = ?", (ident,)
        ).fetchone()[0]
        self._announce(ident, version, "delete")

    def _announce(self, ident: int, version: int, op: str) -> None:
        payload = {
            "schema": NOTIFY_GEOFENCES.schema,
            "geofence_id": ident,
            "version": version,
            "op": op,
        }
        assert_valid(Message(NOTIFY_GEOFENCES.topic(), payload, 1, False))
        self.api_bus.publish(NOTIFY_GEOFENCES, payload)

    # Reads -----------------------------------------------------------------------------------

    def tracker(self, dev: int) -> sqlite3.Row:
        row: sqlite3.Row = self.db.execute(
            "SELECT * FROM trackers WHERE dev_id = ?", (dev,)
        ).fetchone()
        assert row is not None, f"no tracker row for {dev}"
        return row

    def alerts(self, kind: str | None = None) -> list[sqlite3.Row]:
        where, args = ("WHERE kind = ?", (kind,)) if kind else ("", ())
        return list(self.db.execute(f"SELECT * FROM alerts {where} ORDER BY alert_id", args))

    def trail(self, dev: int) -> list[tuple[int, int, int]]:
        return [
            (r[0], r[1], r[2])
            for r in self.db.execute(
                "SELECT fix_time, lat_e7, lon_e7 FROM trail_points WHERE dev_id = ? "
                "ORDER BY fix_time",
                (dev,),
            )
        ]

    def membership(self, fence: int, dev: int) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.db.execute(
            "SELECT * FROM geofence_membership WHERE geofence_id = ? AND dev_id = ?",
            (fence, dev),
        ).fetchone()
        return row

    def changes(self, entity: str) -> list[dict[str, Any]]:
        return [
            json.loads(r[0])
            for r in self.db.execute(
                "SELECT data FROM changes WHERE entity = ? ORDER BY seq", (entity,)
            )
        ]

    def hints(self) -> list[Message]:
        return self.broker.on(NOTIFY_COMMIT.filter)
