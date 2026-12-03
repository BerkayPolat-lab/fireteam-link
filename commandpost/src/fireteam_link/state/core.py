"""Persist the classroom tracker view and emit committed changes for the dashboard."""

import json
import sqlite3
import time
from collections.abc import Callable
from typing import Any

from shapely.geometry import Point, Polygon

from fireteam_link.bus import Bus, Message
from fireteam_link.bus.topics import DOWN_EVENT_ACK, NOTIFY_COMMIT, UP_STATUS, UP_URGENT
from fireteam_link.protocol.constants import EVENT_RETRY_HORIZON_MS, StatusFlag
from fireteam_link.protocol.ordering import (
    PositionOutcome,
    classify_position,
    comms_loss_threshold_ms,
)
from fireteam_link.storage import now_ms, record_change, transaction, views
from fireteam_link.storage.changes import current_seq

ACTIVE = {"sos": StatusFlag.SOS_ACTIVE, "man_down": StatusFlag.MAN_DOWN_ACTIVE}


def monotonic_ms() -> int:
    return time.monotonic_ns() // 1_000_000


class State:
    """`clock` gives stored times; `monotonic` times communications loss (decision 0017).

    With the default wall clock, intervals use `monotonic_ms`, so a step of the wall clock
    neither raises nor delays the alert; a test that injects one fake clock drives both. The
    monotonic time a tracker was last heard is kept in memory; until a restarted service hears a
    tracker again, the stored wall-clock last-seen stands in for it.
    """

    def __init__(
        self,
        db: sqlite3.Connection,
        bus: Bus,
        clock: Callable[[], int] = now_ms,
        monotonic: Callable[[], int] | None = None,
    ):
        self.db = db
        self.bus = bus
        self.clock = clock
        self.monotonic = monotonic or (monotonic_ms if clock is now_ms else clock)
        self._heard: dict[int, int] = {}  # dev_id -> monotonic ms when last heard

    def uplink(self, message: Message) -> None:
        p = message.payload
        kind = p.get("type")
        if kind not in ("STATUS", "SOS", "MAN_DOWN"):
            return
        spec = UP_STATUS if kind == "STATUS" else UP_URGENT
        dev, ver, counter, received = (
            p.get(k) for k in ("dev_id", "key_ver", "counter", "received_at_ms")
        )
        body = p.get("body")
        if (
            p.get("schema") != spec.schema
            or message.topic != spec.topic(dev=dev)
            or not isinstance(body, dict)
            or any(type(value) is not int for value in (dev, ver, counter, received))
            or p.get("msg_key") != f"{dev}:{ver}:{counter}"
        ):
            return
        fields = ["fix_time", "lat_e7", "lon_e7", "flags"]
        fields += (
            ["battery_mv", "speed_cms", "hdop_x10", "sats"] if kind == "STATUS" else ["event_id"]
        )
        if any(type(body.get(k)) is not int for k in fields):
            return
        now = self.clock()
        with transaction(self.db):
            accepted = self.db.execute(
                "SELECT 1 FROM packets p JOIN devices d USING (dev_id) "
                "WHERE p.msg_key = ? AND p.type = ? AND p.received_at_ms = ? "
                "AND d.enabled = 1 AND p.key_ver = d.key_ver",
                (p["msg_key"], kind, received),
            ).fetchone()
            if accepted is None:
                return
            before = current_seq(self.db)
            last_seen = self._update_tracker(
                p["dev_id"], p["key_ver"], p["counter"], p["received_at_ms"], kind, body, now
            )
        self._heard[p["dev_id"]] = self.monotonic() - max(now - last_seen, 0)
        if kind != "STATUS":
            self.bus.publish(
                DOWN_EVENT_ACK,
                {
                    "schema": DOWN_EVENT_ACK.schema,
                    "request_id": f"event-{dev}-{ver}-{counter}",
                    "msg_key": p["msg_key"],
                    "dev_id": dev,
                    "key_ver": ver,
                    "event_type": kind,
                    "event_id": body["event_id"],
                },
                dev=dev,
            )
        self._hint(before)

    def _update_tracker(
        self,
        dev: int,
        ver: int,
        counter: int,
        received: int,
        kind: str,
        body: dict[str, Any],
        now: int,
    ) -> int:
        """Applies one accepted message and returns the tracker's new last-seen time."""
        db = self.db
        previous = db.execute("SELECT * FROM trackers WHERE dev_id = ?", (dev,)).fetchone()
        row: dict[str, Any] = (
            dict(previous)
            if previous
            else dict(
                db.execute(
                    "INSERT INTO trackers (dev_id, key_ver) VALUES (?, ?) RETURNING *", (dev, ver)
                ).fetchone()
            )
        )
        row["last_seen_at_ms"] = max(row["last_seen_at_ms"] or 0, received)
        flags = StatusFlag(body["flags"])
        if row["last_counter"] is None or (ver, counter) > (row["key_ver"], row["last_counter"]):
            row.update(
                key_ver=ver,
                last_counter=counter,
                flags=int(flags),
                moving=int(bool(flags & StatusFlag.MOVING)),
            )
            if kind == "STATUS":
                row["battery_mv"] = body["battery_mv"]
        position = classify_position(row["fix_time"], body["fix_time"])
        if position in (PositionOutcome.NEW_LATEST, PositionOutcome.LATE_SAMPLE):
            point = db.execute(
                "INSERT OR IGNORE INTO trail_points VALUES (?, ?, ?, ?, ?) RETURNING *",
                (dev, body["fix_time"], body["lat_e7"], body["lon_e7"], received),
            ).fetchone()
            if point:
                record_change(
                    db,
                    "trail_point",
                    f"{dev}:{point['fix_time']}",
                    "upsert",
                    {"dev_id": dev, "point": views.trail_point(point)},
                    now,
                )
        if position is PositionOutcome.NEW_LATEST:
            for column in ("fix_time", "lat_e7", "lon_e7", "speed_cms", "hdop_x10", "sats"):
                row[column] = body.get(column)
            self._fences(dev, row, now, transitions=True)
        if kind != "STATUS":
            self._urgent(dev, ver, counter, received, kind, body, now)
        else:
            for alert_kind, flag in ACTIVE.items():
                if not flags & flag:
                    rows = db.execute(
                        "UPDATE alerts SET cleared_at_ms = ? WHERE dev_id = ? AND kind = ? "
                        "AND cleared_at_ms IS NULL AND (key_ver < ? OR (key_ver = ? AND EXISTS "
                        "(SELECT 1 FROM urgent_events e WHERE e.dev_id = alerts.dev_id "
                        "AND e.key_ver = alerts.key_ver AND e.event_id = alerts.event_id "
                        "AND e.last_counter < ?))) RETURNING *",
                        (now, dev, alert_kind, ver, ver, counter),
                    ).fetchall()
                    for changed in rows:
                        self._alert_change(changed, now)
        if row["comms_lost"] and now - row["last_seen_at_ms"] < comms_loss_threshold_ms(
            bool(row["moving"])
        ):
            row["comms_lost"] = 0
            for changed in db.execute(
                "UPDATE alerts SET cleared_at_ms = ? WHERE dev_id = ? AND kind = 'comms_loss' "
                "AND cleared_at_ms IS NULL RETURNING *",
                (now, dev),
            ).fetchall():
                self._alert_change(changed, now)
        if previous is None or row != dict(previous):
            db.execute(
                "UPDATE trackers SET key_ver=:key_ver, last_seen_at_ms=:last_seen_at_ms, "
                "last_counter=:last_counter, battery_mv=:battery_mv, flags=:flags, moving=:moving, "
                "fix_time=:fix_time, lat_e7=:lat_e7, lon_e7=:lon_e7, speed_cms=:speed_cms, "
                "hdop_x10=:hdop_x10, sats=:sats, comms_lost=:comms_lost WHERE dev_id=:dev_id",
                row,
            )
            self._tracker_change(dev, now)
        return int(row["last_seen_at_ms"])

    def _urgent(
        self,
        dev: int,
        ver: int,
        counter: int,
        received: int,
        kind: str,
        body: dict[str, Any],
        now: int,
    ) -> None:
        event = body["event_id"]
        args = (dev, ver, event)
        previous = self.db.execute(
            "SELECT * FROM urgent_events WHERE dev_id=? AND key_ver=? AND event_id=?", args
        ).fetchone()
        if previous is not None and counter <= previous["last_counter"]:
            return
        if (
            previous is not None
            and received - previous["last_received_at_ms"] < EVENT_RETRY_HORIZON_MS
        ):
            self.db.execute(
                "UPDATE urgent_events SET last_counter=?, last_received_at_ms=?, copies=copies+1 "
                "WHERE dev_id=? AND key_ver=? AND event_id=?",
                (counter, received, *args),
            )
            return
        for old in self.db.execute(
            "UPDATE alerts SET cleared_at_ms=? WHERE dev_id=? AND key_ver=? AND event_id=? "
            "AND cleared_at_ms IS NULL RETURNING *",
            (now, *args),
        ).fetchall():
            self._alert_change(old, now)
        self.db.execute(
            "INSERT OR REPLACE INTO urgent_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                *args,
                kind,
                received,
                received,
                counter,
                counter,
                1,
                body["fix_time"],
                body["lat_e7"],
                body["lon_e7"],
            ),
        )
        self._alert(kind.lower(), dev, now, body, key_ver=ver, event_id=event)

    def _alert(
        self,
        kind: str,
        dev: int,
        now: int,
        position: dict[str, Any],
        *,
        key_ver: int | None = None,
        event_id: int | None = None,
        fence: int | None = None,
    ) -> None:
        fix_time = position["fix_time"] or None
        row = self.db.execute(
            "INSERT INTO alerts (kind,dev_id,raised_at_ms,cleared_at_ms,"
            "key_ver,event_id,geofence_id,"
            "fix_time,lat_e7,lon_e7) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING *",
            (
                kind,
                dev,
                now,
                now if fence is not None else None,
                key_ver,
                event_id,
                fence,
                fix_time,
                position["lat_e7"] if fix_time else None,
                position["lon_e7"] if fix_time else None,
            ),
        ).fetchone()
        self._alert_change(row, now)

    def _alert_change(self, row: sqlite3.Row, now: int) -> None:
        record_change(self.db, "alert", str(row["alert_id"]), "upsert", views.alert(row), now)

    def _tracker_change(self, dev: int, now: int) -> None:
        row = self.db.execute("SELECT * FROM trackers WHERE dev_id=?", (dev,)).fetchone()
        record_change(self.db, "tracker", str(dev), "upsert", views.tracker(row), now)

    def _fences(self, dev: int, position: dict[str, Any], now: int, *, transitions: bool) -> None:
        point = Point(position["lon_e7"] / 1e7, position["lat_e7"] / 1e7)
        for fence in self.db.execute(
            "SELECT * FROM geofences WHERE deleted_at_ms IS NULL"
        ).fetchall():
            ident, version = fence["geofence_id"], fence["version"]
            inside = Polygon(json.loads(fence["polygon"])["coordinates"][0]).covers(point)
            previous = self.db.execute(
                "SELECT * FROM geofence_membership WHERE geofence_id=? AND dev_id=?", (ident, dev)
            ).fetchone()
            if (
                transitions
                and previous is not None
                and previous["geofence_version"] == version
                and bool(previous["inside"]) != inside
            ):
                self._alert(
                    "geofence_enter" if inside else "geofence_exit", dev, now, position, fence=ident
                )
            if previous is None or (version, position["fix_time"]) != (
                previous["geofence_version"],
                previous["fix_time"],
            ):
                self.db.execute(
                    "INSERT OR REPLACE INTO geofence_membership VALUES (?,?,?,?,?,?)",
                    (ident, dev, int(inside), version, position["fix_time"], now),
                )

    def geofences(self) -> None:
        with transaction(self.db):
            self.db.execute(
                "DELETE FROM geofence_membership WHERE geofence_id IN "
                "(SELECT geofence_id FROM geofences WHERE deleted_at_ms IS NOT NULL)"
            )
            for row in self.db.execute(
                "SELECT * FROM trackers WHERE fix_time IS NOT NULL"
            ).fetchall():
                self._fences(row["dev_id"], dict(row), self.clock(), transitions=False)

    def tick(self) -> None:
        now, monotonic = self.clock(), self.monotonic()
        with transaction(self.db):
            before = current_seq(self.db)
            for row in self.db.execute(
                "SELECT t.* FROM trackers t JOIN devices d USING (dev_id) WHERE d.enabled = 1 "
                "AND t.key_ver = d.key_ver AND t.comms_lost = 0 AND t.last_seen_at_ms IS NOT NULL"
            ).fetchall():
                dev = row["dev_id"]
                heard = self._heard.get(dev)
                silent = now - row["last_seen_at_ms"] if heard is None else monotonic - heard
                if silent >= comms_loss_threshold_ms(bool(row["moving"])):
                    self.db.execute("UPDATE trackers SET comms_lost=1 WHERE dev_id=?", (dev,))
                    self._alert("comms_loss", dev, now, dict(row))
                    self._tracker_change(dev, now)
        self._hint(before)

    def _hint(self, before: int) -> None:
        after = current_seq(self.db)
        if after > before:
            self.bus.publish(
                NOTIFY_COMMIT, {"schema": NOTIFY_COMMIT.schema, "service": "state", "seq": after}
            )
