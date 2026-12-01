"""Migration, owner enforcement, consistent snapshots and retention boundaries."""

import sqlite3
from pathlib import Path

import pytest

from fireteam_link.api.core import ApiStore
from fireteam_link.protocol.constants import PI_PURGE_BATCH_ROWS
from fireteam_link.state.retention import purge_trails
from fireteam_link.storage import (
    SCHEMA_VERSION,
    connect,
    migrate,
    record_change,
    transaction,
    views,
)
from fireteam_link.storage.changes import current_seq
from tests.api.conftest import REPO, Rig

pytestmark = [pytest.mark.phase8, pytest.mark.decision("0015")]


@pytest.mark.req("P8-R02")
def test_real_migrations_match_reference_schema_and_preserve_existing_rows(tmp_path: Path) -> None:
    path = tmp_path / "migrated.db"
    assert migrate(path) == 0
    db = connect(path, "ingest")
    db.execute("INSERT INTO devices VALUES (1, 'T1', 3, 1, 0)")
    reference = sqlite3.connect(":memory:")
    reference.executescript((REPO / "protocol/storage/schema.sql").read_text())
    query = "SELECT name, type, sql FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name"
    assert [tuple(r) for r in db.execute(query)] == reference.execute(query).fetchall()
    db.close()
    assert migrate(path) == SCHEMA_VERSION
    reopened = connect(path, "api")
    assert reopened.execute("SELECT label FROM devices").fetchone()[0] == "T1"
    for pragma, expected in (
        ("journal_mode", "wal"),
        ("foreign_keys", 1),
        ("synchronous", 2),
        ("busy_timeout", 5000),
    ):
        assert reopened.execute(f"PRAGMA {pragma}").fetchone()[0] == expected
    reopened.close()
    reference.close()


@pytest.mark.req("P8-R03")
@pytest.mark.decision("0044")
def test_snapshot_remains_at_one_wal_commit_during_a_concurrent_write(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.tracker()
    db = rig.owner("api")
    original = views.device
    committed = False

    def device(row: sqlite3.Row) -> dict[str, object]:
        nonlocal committed
        if not committed:
            committed = True
            rig.tracker(lat=410000000)
        return original(row)

    monkeypatch.setattr(views, "device", device)
    snapshot = ApiStore(db, rig.clock).snapshot(
        {s: False for s in ("api", "ingest", "state", "outbox")}
    )
    assert snapshot["seq"] == 1
    assert snapshot["trackers"][0]["fix"]["lat"] == 40.5
    assert current_seq(db) == 2
    db.close()


@pytest.mark.req("P8-R06")
@pytest.mark.decision("0020")
def test_trail_retention_uses_state_owner_and_preserves_other_entities(rig: Rig) -> None:
    rig.tracker()
    rig.outbox.submit("course-retention-0001", "Hello", [1])
    cutoff = rig.clock() // 1000 - 30 * 86400
    db = rig.owner("state")
    db.executemany(
        "INSERT INTO trail_points VALUES (1, ?, 0, 0, ?)",
        [(cutoff - 1, rig.clock()), (cutoff, rig.clock()), (cutoff + 1, rig.clock())],
    )
    before = current_seq(db)
    assert purge_trails(db, rig.clock()) == 1
    assert [r[0] for r in db.execute("SELECT fix_time FROM trail_points ORDER BY fix_time")] == [
        cutoff,
        cutoff + 1,
    ]
    assert db.execute("SELECT count(*) FROM trackers").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    assert current_seq(db) == before
    api = rig.owner("api")
    with pytest.raises(sqlite3.DatabaseError, match="authorized"):
        purge_trails(api, rig.clock())
    api.close()
    db.close()


@pytest.mark.req("P8-R06")
@pytest.mark.decision("0020")
@pytest.mark.decision("0044")
def test_retention_is_batched_and_change_high_water_mark_survives_empty_log(rig: Rig) -> None:
    db = rig.owner("state")
    old = rig.clock() // 1000 - 31 * 86400
    db.executemany(
        "INSERT INTO trail_points VALUES (1, ?, 0, 0, 0)",
        [(old - i,) for i in range(PI_PURGE_BATCH_ROWS + 1)],
    )
    assert purge_trails(db, rig.clock()) == PI_PURGE_BATCH_ROWS
    assert purge_trails(db, rig.clock()) == 1
    rig.tracker()
    api = rig.owner("api")
    # Every row is old for this purge, but AUTOINCREMENT must retain the committed sequence.
    store = ApiStore(api, lambda: rig.clock() + 25 * 3_600_000)
    assert store.purge_changes() == 1
    assert current_seq(api) == 1
    assert store.changes(0)[0] == "after_seq_expired"
    assert store.changes(1) == (None, [], 1)
    with transaction(db):
        assert record_change(db, "tracker", "1", "delete", {"dev_id": 1}, rig.clock()) == 2
    db.close()
    api.close()


@pytest.mark.req("P8-R06")
def test_outbox_replay_retains_sequence_after_change_history_is_purged(rig: Rig) -> None:
    first = rig.outbox.submit("course-retention-0001", "Hello", [1])
    db = rig.owner("api")
    db.execute("DELETE FROM changes")
    assert rig.outbox.submit("course-retention-0001", "Hello", [1])["seq"] == first["seq"]
    db.close()


@pytest.mark.req("P8-R02")
def test_commit_failure_rolls_back_and_leaves_connection_reusable() -> None:
    db = sqlite3.connect(":memory:", autocommit=True)
    db.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")
    db.set_authorizer(
        lambda action, arg1, *_rest: (
            sqlite3.SQLITE_DENY
            if action == sqlite3.SQLITE_TRANSACTION and arg1 == "COMMIT"
            else sqlite3.SQLITE_OK
        )
    )
    try:
        with pytest.raises(sqlite3.DatabaseError, match="authorized"), transaction(db):
            db.execute("INSERT INTO sample VALUES (1)")
        assert not db.in_transaction
        assert db.execute("SELECT count(*) FROM sample").fetchone()[0] == 0
        db.set_authorizer(None)
        with transaction(db):
            db.execute("INSERT INTO sample VALUES (2)")
        assert db.execute("SELECT id FROM sample").fetchone()[0] == 2
    finally:
        db.close()


@pytest.mark.req("P8-R06")
@pytest.mark.decision("0018")
def test_session_cleanup_preserves_active_token_until_expiry_boundary(rig: Rig) -> None:
    rig.login()
    db = rig.owner("api")
    store = ApiStore(db, rig.clock)
    rig.clock.now += 12 * 3_600_000 - 1
    assert store.purge_sessions() == 0
    rig.clock.now += 1
    assert store.purge_sessions() == 1
    assert rig.client.get("/api/v1/session").status_code == 401
    db.close()
