"""Display shapes shared by snapshot reads and change-log writers (decision 0016)."""

import json
import sqlite3
from typing import Any

from fireteam_link.protocol.constants import StatusFlag

type View = dict[str, Any]


def device(row: sqlite3.Row) -> View:
    return {"dev_id": row["dev_id"], "label": row["label"], "enabled": bool(row["enabled"])}


def tracker(row: sqlite3.Row) -> View:
    flags = StatusFlag(row["flags"])
    fix = None
    if row["fix_time"]:
        fix = {
            "valid": bool(flags & StatusFlag.FIX_VALID),
            "fix_time": row["fix_time"],
            "lat": row["lat_e7"] / 1e7,
            "lon": row["lon_e7"] / 1e7,
            "speed_mps": (row["speed_cms"] or 0) / 100,
            "hdop": row["hdop_x10"] / 10 if row["hdop_x10"] is not None else None,
            "sats": row["sats"] or 0,
        }
    return {
        "dev_id": row["dev_id"],
        "last_seen_at_ms": row["last_seen_at_ms"],
        "fix": fix,
        "battery_v": row["battery_mv"] / 1000 if row["battery_mv"] is not None else None,
        "moving": bool(row["moving"]),
        "comms_lost": bool(row["comms_lost"]),
        "flags": {
            name: bool(flags & flag)
            for name, flag in (
                ("sos_active", StatusFlag.SOS_ACTIVE),
                ("man_down_countdown", StatusFlag.MAN_DOWN_COUNTDOWN),
                ("man_down_active", StatusFlag.MAN_DOWN_ACTIVE),
                ("low_battery", StatusFlag.LOW_BATTERY),
                ("relay_enabled", StatusFlag.RELAY_ENABLED),
                ("imu_fault", StatusFlag.IMU_FAULT),
            )
        },
    }


def trail_point(row: sqlite3.Row) -> list[int | float]:
    return [row["fix_time"], row["lat_e7"] / 1e7, row["lon_e7"] / 1e7]


def alert(row: sqlite3.Row) -> View:
    value = {
        k: row[k]
        for k in (
            "alert_id",
            "kind",
            "dev_id",
            "raised_at_ms",
            "cleared_at_ms",
            "key_ver",
            "event_id",
            "geofence_id",
            "fix_time",
        )
    }
    return {
        **value,
        "lat": row["lat_e7"] / 1e7 if row["lat_e7"] is not None else None,
        "lon": row["lon_e7"] / 1e7 if row["lon_e7"] is not None else None,
    }


def geofence(row: sqlite3.Row) -> View:
    return {
        "geofence_id": row["geofence_id"],
        "name": row["name"],
        "polygon": json.loads(row["polygon"]),
        "version": row["version"],
        "created_at_ms": row["created_at_ms"],
        "updated_at_ms": row["updated_at_ms"],
    }


def delivery(row: sqlite3.Row) -> View:
    return {
        k: row[k]
        for k in (
            "delivery_id",
            "dev_id",
            "key_ver",
            "cmd_id",
            "status",
            "attempts",
            "next_attempt_at_ms",
            "acked_at_ms",
            "ack_result",
        )
    }


def message(db: sqlite3.Connection, row: sqlite3.Row) -> View:
    return {
        "message_id": row["message_id"],
        "client_ref": row["client_ref"],
        "text": row["text"],
        "recipients": json.loads(row["recipients"]),
        "created_at_ms": row["created_at_ms"],
        "deliveries": [
            delivery(d)
            for d in db.execute(
                "SELECT * FROM deliveries WHERE message_id = ? ORDER BY dev_id",
                (row["message_id"],),
            )
        ],
    }


def gateway(db: sqlite3.Connection) -> View:
    row = db.execute("SELECT * FROM gateway_status WHERE id = 1").fetchone()
    return {
        "connected": bool(row["connected"]) if row else False,
        "radio_profile": "FL1" if row and row["radio_profile_id"] == 1 else None,
    }
