"""The transactional change log (decision 0013, spec section 11)."""

import json
import sqlite3
from collections.abc import Mapping
from typing import Final, Literal

Entity = Literal[
    "device", "tracker", "trail_point", "alert", "geofence", "message", "delivery", "gateway"
]
Op = Literal["upsert", "delete"]

ENTITIES: Final = frozenset(
    {"device", "tracker", "trail_point", "alert", "geofence", "message", "delivery", "gateway"}
)


def current_seq(db: sqlite3.Connection) -> int:
    """Committed high-water mark, including when retention removed every change row."""
    row = db.execute("SELECT seq FROM sqlite_sequence WHERE name = 'changes'").fetchone()
    return int(row[0]) if row else 0


def record_change(
    db: sqlite3.Connection,
    entity: Entity,
    key: str,
    op: Op,
    data: Mapping[str, object],
    committed_at_ms: int,
) -> int:
    """Appends one change inside the caller's transaction and returns its `seq`.

    `data` is the entity's full new state for `upsert`, in the API's display shape (the OpenAPI
    component named by `x-fl-data-schemas`), or its key fields for `delete`.
    """
    if entity not in ENTITIES:
        raise ValueError(f"unknown entity {entity!r}")
    row = db.execute(
        "INSERT INTO changes (committed_at_ms, entity, entity_key, op, data) "
        "VALUES (?, ?, ?, ?, ?) RETURNING seq",
        (committed_at_ms, entity, key, op, json.dumps(data, separators=(",", ":"))),
    ).fetchone()
    return int(row[0])
