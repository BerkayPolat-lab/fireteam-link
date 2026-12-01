"""Consistent read views and API-owned writes. All calls run on the database worker."""

import json
import sqlite3
import statistics
from collections.abc import Callable
from typing import Any

from fireteam_link.api.models import GeofenceIn
from fireteam_link.protocol.constants import (
    PI_CHANGES_RETENTION_HOURS,
    PI_PURGE_BATCH_ROWS,
    PI_SNAPSHOT_TRAIL_MINUTES,
)
from fireteam_link.protocol.live_sync import LiveServerSession, ServerAction
from fireteam_link.storage import now_ms, record_change, transaction, views
from fireteam_link.storage.changes import current_seq

type View = dict[str, Any]


class NotFound(Exception):
    """A requested resource does not exist or has been deleted."""


class ApiStore:
    def __init__(self, db: sqlite3.Connection, clock: Callable[[], int] = now_ms) -> None:
        self.db, self.clock = db, clock

    def snapshot(self, services: dict[str, bool]) -> View:
        self.db.execute("BEGIN")
        try:
            now = self.clock()
            # Read the sequence first to establish the WAL snapshot before any entity read.
            seq = current_seq(self.db)
            devices = [
                views.device(r) for r in self.db.execute("SELECT * FROM devices ORDER BY dev_id")
            ]
            trackers = [
                views.tracker(r) for r in self.db.execute("SELECT * FROM trackers ORDER BY dev_id")
            ]
            trails: dict[str, list[list[int | float]]] = {str(d["dev_id"]): [] for d in devices}
            for row in self.db.execute(
                "SELECT * FROM trail_points WHERE fix_time * 1000 >= ? ORDER BY dev_id, fix_time",
                (now - PI_SNAPSHOT_TRAIL_MINUTES * 60_000,),
            ):
                trails.setdefault(str(row["dev_id"]), []).append(views.trail_point(row))
            result = {
                "seq": seq,
                "server_time_ms": now,
                "config": {
                    "trail_window_minutes": PI_SNAPSHOT_TRAIL_MINUTES,
                    "max_text_chars": 48,
                    "comms_loss_moving_s": 35,
                    "comms_loss_still_s": 200,
                },
                "devices": devices,
                "trackers": trackers,
                "trails": trails,
                "alerts": {
                    "active": [
                        views.alert(r)
                        for r in self.db.execute(
                            "SELECT * FROM alerts WHERE cleared_at_ms IS NULL "
                            "ORDER BY alert_id DESC"
                        )
                    ],
                    "recent": self.page("alerts", None, 50)["alerts"],
                },
                "geofences": [
                    views.geofence(r)
                    for r in self.db.execute(
                        "SELECT * FROM geofences WHERE deleted_at_ms IS NULL ORDER BY geofence_id"
                    )
                ],
                "messages": self.page("messages", None, 50)["messages"],
                "gateway": views.gateway(self.db),
                "services": dict(services),
            }
        finally:
            self.db.execute("ROLLBACK")
        return result

    def health(self, services: dict[str, bool]) -> View:
        points = self.db.execute(
            "SELECT received_at_ms, fix_time FROM trail_points "
            "ORDER BY received_at_ms DESC LIMIT 31"
        ).fetchall()
        skew = statistics.median(r[0] / 1000 - r[1] for r in points) if points else None
        return {
            "server_time_ms": self.clock(),
            "services": dict(services),
            "gateway": views.gateway(self.db),
            "clock_skew_s": skew,
        }

    def submitted(self, client_ref: str) -> View | None:
        """Return the committed message and its matching sequence, never a bus-supplied view."""
        self.db.execute("BEGIN")
        try:
            seq = current_seq(self.db)
            row = self.db.execute(
                "SELECT * FROM messages WHERE client_ref = ?", (client_ref,)
            ).fetchone()
            return {"seq": seq, "message": views.message(self.db, row)} if row else None
        finally:
            self.db.execute("ROLLBACK")

    def trail(self, dev: int, from_ms: int, to_ms: int) -> View:
        if not self.db.execute("SELECT 1 FROM devices WHERE dev_id = ?", (dev,)).fetchone():
            raise NotFound("Unknown tracker")
        return {
            "dev_id": dev,
            "points": [
                views.trail_point(r)
                for r in self.db.execute(
                    "SELECT * FROM trail_points WHERE dev_id = ? AND fix_time * 1000 >= ? "
                    "AND fix_time * 1000 <= ? ORDER BY fix_time",
                    (dev, from_ms, to_ms),
                )
            ],
        }

    def page(self, table: str, before: int | None, limit: int) -> View:
        if table not in ("messages", "alerts"):
            raise ValueError("unsupported history table")
        key = "message_id" if table == "messages" else "alert_id"
        # Every stored SQLite ID is below an unbounded API cursor larger than int64.
        if before is not None and before > 2**63 - 1:
            before = None
        rows = self.db.execute(
            f"SELECT * FROM {table} WHERE (? IS NULL OR {key} < ?) ORDER BY {key} DESC LIMIT ?",
            (before, before, limit + 1),
        ).fetchall()
        return {
            table: [
                views.message(self.db, r) if table == "messages" else views.alert(r)
                for r in rows[:limit]
            ],
            "next_before_id": rows[limit - 1][key] if len(rows) > limit else None,
        }

    def fence(self, body: GeofenceIn | None, ident: int | None = None) -> tuple[View, int]:
        now = self.clock()
        if ident is not None and ident > 2**63 - 1:
            raise NotFound("Unknown geofence")
        with transaction(self.db):
            if (
                ident is not None
                and not self.db.execute(
                    "SELECT 1 FROM geofences WHERE geofence_id = ? AND deleted_at_ms IS NULL",
                    (ident,),
                ).fetchone()
            ):
                raise NotFound("Unknown geofence")
            if body is None:
                self.db.execute(
                    "UPDATE geofences SET deleted_at_ms = ?, updated_at_ms = ?, "
                    "version = version + 1 WHERE geofence_id = ?",
                    (now, now, ident),
                )
            elif ident is None:
                ident = int(
                    self.db.execute(
                        "INSERT INTO geofences (name, polygon, created_at_ms, updated_at_ms) "
                        "VALUES (?, ?, ?, ?) RETURNING geofence_id",
                        (body.name, body.polygon.model_dump_json(), now, now),
                    ).fetchone()[0]
                )
            else:
                self.db.execute(
                    "UPDATE geofences SET name = ?, polygon = ?, version = version + 1, "
                    "updated_at_ms = ? WHERE geofence_id = ?",
                    (body.name, body.polygon.model_dump_json(), now, ident),
                )
            row = self.db.execute(
                "SELECT * FROM geofences WHERE geofence_id = ?", (ident,)
            ).fetchone()
            value = views.geofence(row)
            seq = record_change(
                self.db,
                "geofence",
                str(ident),
                "delete" if body is None else "upsert",
                {"geofence_id": ident} if body is None else value,
                now,
            )
        return value, seq

    def changes(self, after: int) -> tuple[str | None, list[View], int]:
        self.db.execute("BEGIN")
        try:
            newest = current_seq(self.db)
            first = self.db.execute("SELECT min(seq) FROM changes").fetchone()[0]
            oldest = int(first) if first is not None else newest + 1
            outcome = LiveServerSession(oldest, newest).subscribe(after)
            if outcome.action is ServerAction.RESYNC:
                return outcome.reason, [], newest
            rows = self.db.execute(
                "SELECT * FROM changes WHERE seq > ? ORDER BY seq", (after,)
            ).fetchall()
            messages = [
                {
                    "type": "change",
                    "seq": r["seq"],
                    "committed_at_ms": r["committed_at_ms"],
                    "entity": r["entity"],
                    "key": r["entity_key"],
                    "op": r["op"],
                    "data": json.loads(r["data"]),
                }
                for r in rows
            ]
            if [r["seq"] for r in messages] != list(range(after + 1, newest + 1)):
                return "after_seq_expired", [], newest
            return None, messages, newest
        finally:
            self.db.execute("ROLLBACK")

    def purge_changes(self) -> int:
        with transaction(self.db):
            cursor = self.db.execute(
                "DELETE FROM changes WHERE seq IN "
                "(SELECT seq FROM changes WHERE committed_at_ms < ? "
                "ORDER BY seq LIMIT ?)",
                (self.clock() - PI_CHANGES_RETENTION_HOURS * 3_600_000, PI_PURGE_BATCH_ROWS),
            )
        return cursor.rowcount

    def purge_sessions(self) -> int:
        from fireteam_link.api.auth import IDLE_MS

        now = self.clock()
        with transaction(self.db):
            cursor = self.db.execute(
                "DELETE FROM sessions WHERE expires_at_ms <= ? OR last_used_at_ms <= ?",
                (now, now - IDLE_MS),
            )
        return cursor.rowcount
