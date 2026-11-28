"""Reference SQLite schema (plan P2) and its table ownership (plan P0)."""

import re
import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from fireteam_link.protocol.packet import REJECT_REASONS

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R14"),
    pytest.mark.decision("0015"),
    pytest.mark.decision("0013"),
]

REPO = Path(__file__).resolve().parents[3]
SCHEMA = REPO / "protocol" / "storage" / "schema.sql"

# Plan P0 ownership table.
OWNERS: dict[str, str] = {
    **dict.fromkeys(
        ("devices", "device_link_state", "packets", "rejections", "gateway_status"), "ingest"
    ),
    **dict.fromkeys(
        ("trackers", "trail_points", "urgent_events", "alerts", "geofence_membership"), "state"
    ),
    **dict.fromkeys(("messages", "deliveries", "delivery_attempts", "cmd_ids"), "outbox"),
    **dict.fromkeys(("geofences", "sessions"), "api"),
    "changes": "all writers append; api purges",
}
PRAGMAS = (
    "PRAGMA journal_mode = WAL",
    "PRAGMA synchronous = FULL",
    "PRAGMA foreign_keys = ON",
    "PRAGMA busy_timeout = 5000",
)
T = 1794787260000

SAMPLE_ROWS: dict[str, tuple[str, tuple[object, ...]]] = {
    "devices": ("INSERT INTO devices VALUES (?, ?, ?, ?, ?)", (2, "T2", 3, 1, T)),
    "device_link_state": (
        "INSERT INTO device_link_state VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (2, 3, 4127, -1, 212, 211, 1, T),
    ),
    "packets": (
        "INSERT INTO packets VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("2:3:4127", 2, 3, 4127, "SOS", T, -874, 29, -1200, 512000, 1, 3),
    ),
    "rejections": (
        "INSERT INTO rejections VALUES (NULL, ?, ?, ?, ?, ?, ?, ?)",
        (T, "auth_failed", 2, 4128, 44, -900, 20),
    ),
    "gateway_status": (
        "INSERT INTO gateway_status VALUES (1, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (0xDEADBEEF, "0.1.0", 1, T, T, 10, 0, 4, 0, 0, 0, T),
    ),
    "geofences": (
        "INSERT INTO geofences VALUES (4, ?, ?, 1, ?, ?, NULL)",
        ("Rally point", '{"type":"Polygon","coordinates":[]}', T, T),
    ),
    "trackers": (
        "INSERT INTO trackers VALUES (2, 3, ?, 4128, 4012, 3, 1, ?, ?, ?, 140, 9, 11, 0)",
        (T, 1794787254, 405000123, -740000456),
    ),
    "trail_points": (
        "INSERT INTO trail_points VALUES (2, ?, ?, ?, ?)",
        (1794787254, 405000123, -740000456, T),
    ),
    "urgent_events": (
        "INSERT INTO urgent_events VALUES (2, 3, 17, 'SOS', ?, ?, 4120, 4127, 2, ?, ?, ?)",
        (T, T, 1794787195, 405000123, -740000456),
    ),
    "alerts": (
        "INSERT INTO alerts VALUES (NULL, 'sos', 2, ?, NULL, 3, 17, NULL, ?, ?, ?)",
        (T, 1794787195, 405000123, -740000456),
    ),
    "geofence_membership": (
        "INSERT INTO geofence_membership VALUES (4, 2, 1, 1, ?, ?)",
        (1794787254, T),
    ),
    "messages": (
        "INSERT INTO messages VALUES (7, ?, ?, ?, ?)",
        ("q3Zk8vN1xT0bLm4R", "Hold at checkpoint B", "[2]", T),
    ),
    "deliveries": (
        "INSERT INTO deliveries VALUES (42, 7, 2, 3, 9, 'sent', 3, ?, NULL, NULL)",
        (T,),
    ),
    "delivery_attempts": (
        "INSERT INTO delivery_attempts VALUES (NULL, 42, 3, 'd-42-a3', ?, 'sent', 211, 0, 98, ?)",
        (T, T),
    ),
    "cmd_ids": ("INSERT INTO cmd_ids VALUES (2, 3, 10)", ()),
    "sessions": (
        "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
        (bytes(32), T, T, T + 86_400_000, "10.42.0.23"),
    ),
    "changes": (
        "INSERT INTO changes (committed_at_ms, entity, entity_key, op, data) "
        "VALUES (?, ?, ?, ?, ?)",
        (T, "alert", "1", "upsert", '{"alert_id":1,"kind":"sos"}'),
    ),
}


def connect(path: str) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None)
    for pragma in PRAGMAS:
        db.execute(pragma)
    return db


@pytest.fixture
def db() -> Iterator[sqlite3.Connection]:
    conn = connect(":memory:")
    conn.executescript(SCHEMA.read_text())
    yield conn
    conn.close()


@pytest.fixture
def populated(db: sqlite3.Connection) -> sqlite3.Connection:
    for sql, params in SAMPLE_ROWS.values():
        db.execute(sql, params)
    return db


def tables(db: sqlite3.Connection) -> dict[str, str]:
    rows = db.execute(
        "SELECT name, sql FROM sqlite_schema WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {str(name): str(sql) for name, sql in rows}


def test_schema_applies_to_empty_database(db: sqlite3.Connection) -> None:
    assert set(tables(db)) == set(OWNERS)
    assert db.execute("PRAGMA user_version").fetchone() == (1,)
    assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)


def test_schema_applies_to_file_database_with_pragmas(tmp_path: Path) -> None:
    conn = connect(str(tmp_path / "fireteam.db"))
    try:
        conn.executescript(SCHEMA.read_text())
        assert conn.execute("PRAGMA journal_mode").fetchone() == ("wal",)
        assert conn.execute("PRAGMA synchronous").fetchone() == (2,)  # FULL
        assert conn.execute("PRAGMA foreign_keys").fetchone() == (1,)
        assert conn.execute("PRAGMA busy_timeout").fetchone() == (5000,)
        assert conn.execute("PRAGMA user_version").fetchone() == (1,)
    finally:
        conn.close()


def test_header_lists_connection_pragmas() -> None:
    header = SCHEMA.read_text().split("PRAGMA user_version", 1)[0]
    for pragma in PRAGMAS:
        assert f"--   {pragma};" in header


def test_every_table_is_strict(db: sqlite3.Connection) -> None:
    for name, (strict,) in (
        (n, db.execute("SELECT strict FROM pragma_table_list WHERE name = ?", (n,)).fetchone())
        for n in tables(db)
    ):
        assert strict == 1, f"{name} is not STRICT"


def test_every_table_has_exactly_one_matching_owner_comment() -> None:
    lines = SCHEMA.read_text().splitlines()
    found: dict[str, list[str]] = {}
    for i, line in enumerate(lines):
        match = re.match(r"CREATE TABLE (\w+)", line)
        if match:
            above = lines[i - 1]
            assert above.startswith("-- owner: "), f"no owner comment above {match[1]}"
            found.setdefault(match[1], []).append(above.removeprefix("-- owner: "))
    assert found == {table: [owner] for table, owner in OWNERS.items()}
    assert sum(line.startswith("-- owner: ") for line in lines) == len(OWNERS)


def test_times_use_ms_suffix(db: sqlite3.Connection) -> None:
    for name in tables(db):
        for _, column, col_type, *_ in db.execute(f"PRAGMA table_info({name})"):
            assert col_type in {"INTEGER", "TEXT", "BLOB"}, f"{name}.{column}: {col_type}"
            if ("_at" in column or "time" in column) and column != "fix_time":
                assert column.endswith("_ms"), f"{name}.{column} should end in _ms"


def test_sample_rows_insert_into_every_table(populated: sqlite3.Connection) -> None:
    assert set(SAMPLE_ROWS) == set(OWNERS)
    for name in OWNERS:
        assert populated.execute(f"SELECT count(*) FROM {name}").fetchone() == (1,), name
    assert populated.execute("PRAGMA foreign_key_check").fetchall() == []


def test_device_link_state_holds_full_64_bit_windows(populated: sqlite3.Connection) -> None:
    bitmap = 0xFFFF_FFFF_FFFF_FFFF
    signed = bitmap - (1 << 64)
    populated.execute(
        "UPDATE device_link_state SET uplink_bitmap = ?, downlink_bitmap = ?, "
        "downlink_next = downlink_next + 1 WHERE dev_id = 2 AND key_ver = 3",
        (signed, signed),
    )
    row = populated.execute(
        "SELECT uplink_bitmap, downlink_next FROM device_link_state WHERE dev_id = 2"
    ).fetchone()
    assert row == (signed, 213)
    assert row[0] & bitmap == bitmap


VIOLATIONS: dict[str, tuple[str, tuple[object, ...]]] = {
    "second-alert-same-event": (
        "INSERT INTO alerts VALUES (NULL, 'sos', 2, ?, NULL, 3, 17, NULL, NULL, NULL, NULL)",
        (T + 1,),
    ),
    "second-urgent-event-row": (
        "INSERT INTO urgent_events VALUES (2, 3, 17, 'SOS', ?, ?, 4130, 4130, 1, 0, 0, 0)",
        (T, T),
    ),
    "delivery-unknown-device": (
        "INSERT INTO deliveries VALUES (43, 7, 9, 1, 1, 'pending', 0, NULL, NULL, NULL)",
        (),
    ),
    "alert-invalid-kind": (
        "INSERT INTO alerts VALUES (NULL, 'fire', 2, ?, NULL, NULL, NULL, NULL, NULL, NULL, NULL)",
        (T,),
    ),
    "delivery-attempts-over-8": ("UPDATE deliveries SET attempts = 9 WHERE delivery_id = 42", ()),
    "trail-point-duplicate": (
        "INSERT INTO trail_points VALUES (2, 1794787254, 0, 0, ?)",
        (T,),
    ),
    "change-not-json": (
        "INSERT INTO changes (committed_at_ms, entity, entity_key, op, data) "
        "VALUES (?, 'alert', '1', 'upsert', '{not json')",
        (T,),
    ),
    "change-unknown-op": (
        "INSERT INTO changes (committed_at_ms, entity, entity_key, op, data) "
        "VALUES (?, 'alert', '1', 'merge', '{}')",
        (T,),
    ),
    "strict-type-mismatch": ("UPDATE trackers SET battery_mv = 'full' WHERE dev_id = 2", ()),
    "device-id-broadcast": ("INSERT INTO devices VALUES (255, 'X', 1, 1, 0)", ()),
    "message-text-non-ascii": (
        "INSERT INTO messages VALUES (8, 'rrrrrrrrrrrrrrrr', ?, '[2]', 0)",
        ("Hold at B\N{RIGHT SINGLE QUOTATION MARK}s line",),
    ),
    "message-text-too-long": (
        "INSERT INTO messages VALUES (8, 'rrrrrrrrrrrrrrrr', ?, '[2]', 0)",
        ("A" * 49,),
    ),
    "message-duplicate-client-ref": (
        "INSERT INTO messages VALUES (8, 'q3Zk8vN1xT0bLm4R', 'Hi', '[2]', 0)",
        (),
    ),
    "delivery-duplicate-cmd-id": (
        "INSERT INTO deliveries VALUES (43, 7, 2, 3, 9, 'pending', 0, NULL, NULL, NULL)",
        (),
    ),
    "second-gateway-status-row": (
        "INSERT INTO gateway_status (id, connected, updated_at_ms) VALUES (2, 0, 0)",
        (),
    ),
    "session-token-hash-wrong-length": (
        "INSERT INTO sessions VALUES (?, 0, 0, 0, 'x')",
        (bytes(16),),
    ),
}


@pytest.mark.parametrize("case", sorted(VIOLATIONS))
def test_constraint_violation_is_rejected(populated: sqlite3.Connection, case: str) -> None:
    sql, params = VIOLATIONS[case]
    with pytest.raises(sqlite3.IntegrityError):
        populated.execute(sql, params)


def test_printable_ascii_text_is_accepted(populated: sqlite3.Connection) -> None:
    text = "".join(chr(c) for c in range(0x20, 0x7F))[:48]
    populated.execute(
        "INSERT INTO messages VALUES (8, 'rrrrrrrrrrrrrrrr', ?, '\"all\"', 0)", (text,)
    )


def test_change_seq_is_never_reused(populated: sqlite3.Connection) -> None:
    insert = SAMPLE_ROWS["changes"][0]
    params = SAMPLE_ROWS["changes"][1]
    seq = populated.execute(insert + " RETURNING seq", params).fetchone()[0]
    populated.execute("DELETE FROM changes")
    assert populated.execute(insert + " RETURNING seq", params).fetchone()[0] == seq + 1


@pytest.mark.phase1
@pytest.mark.req("P1-R14")
@pytest.mark.decision("0015")
def test_rejection_reasons_are_the_spec_reasons() -> None:
    """rejections.reason accepts exactly the reject reasons of spec section 3.4."""
    spec = (REPO / "protocol/spec.md").read_text()
    section = spec[spec.index("### 3.4 Receive order") : spec.index("## 4. Security")]
    in_spec = set(re.findall(r"^\| `(\w+)` \| \d \|", section, re.MULTILINE))
    schema = (REPO / "protocol/storage/schema.sql").read_text()
    table = schema[schema.index("CREATE TABLE rejections") :]
    check = table[table.index("CHECK (reason IN") : table.index(")),")]
    assert set(re.findall(r"'(\w+)'", check)) == in_spec
    assert REJECT_REASONS | {"duplicate", "stale"} == in_spec
