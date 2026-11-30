"""One writer per table (decision 0013), enforced with an SQLite authorizer.

`tests/storage/test_storage.py` checks this table against the `-- owner:` comments in
`protocol/storage/schema.sql`, so the two cannot drift apart.
"""

import sqlite3
from typing import Final

SERVICES: Final = ("ingest", "state", "outbox", "api")

OWNERS: Final[dict[str, frozenset[str]]] = {
    "ingest": frozenset(
        {"devices", "device_link_state", "packets", "rejections", "gateway_status"}
    ),
    "state": frozenset(
        {"trackers", "trail_points", "urgent_events", "alerts", "geofence_membership"}
    ),
    "outbox": frozenset({"messages", "deliveries", "delivery_attempts", "cmd_ids"}),
    "api": frozenset({"geofences", "sessions"}),
}

CHANGE_LOG: Final = "changes"
_WRITES: Final = frozenset({sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE})
# Schema changes belong to the migrate unit only.
_DDL: Final = frozenset(
    {
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
        sqlite3.SQLITE_DROP_INDEX,
    }
)


def install_owner_guard(db: sqlite3.Connection, service: str) -> None:
    """Denies inserts, updates, and deletes on tables `service` does not own.

    Every writer may append to `changes`; only the api may delete from it (it purges the log).
    SQLite's own bookkeeping tables (`sqlite_sequence` for AUTOINCREMENT) stay writable.
    """
    if service not in OWNERS:
        raise ValueError(f"unknown service {service!r}")
    owned = OWNERS[service]

    def authorize(
        action: int, arg1: str | None, _arg2: str | None, _db: str | None, _src: str | None
    ) -> int:
        if action in _DDL:
            return sqlite3.SQLITE_DENY
        if action not in _WRITES or arg1 is None or arg1 in owned:
            return sqlite3.SQLITE_OK
        if arg1.startswith("sqlite_"):
            return sqlite3.SQLITE_OK
        if arg1 == CHANGE_LOG and (action == sqlite3.SQLITE_INSERT or service == "api"):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    db.set_authorizer(authorize)
