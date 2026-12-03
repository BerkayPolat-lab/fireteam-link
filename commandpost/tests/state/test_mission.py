"""Phase 6 gate, full-phase test (plan Phase 6 gate, item 1) and stored-row conformance (item 4).

The two-hour mission of `mission.py` runs through the state service with the bus double. Its
alert log and acknowledgment requests must equal the reviewed golden file
`golden/mission_alerts.json`, and the same mission with restarts at seeded random points, half
of them killing the service inside a transaction, must end in the same final state.

After a reviewed change to the mission or the rules, regenerate the golden file with
`FL_UPDATE_GOLDEN=1 uv run pytest tests/state/test_mission.py`, then review the diff line by line.
"""

import json
import os
import random
import sqlite3
from collections.abc import Iterator
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import Message
from fireteam_link.bus.base import Payload
from fireteam_link.bus.topics import DOWN_EVENT_ACK
from fireteam_link.protocol import vectors
from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.protocol.packet import StatusBody, UrgentBody, decode_packet
from fireteam_link.state.core import State
from fireteam_link.storage import migrate, views
from tests.state.harness import START_MS, StateRig, state_tables, uplink
from tests.state.mission import MISSION_S, START_S, Mission, alert_log, restart_points

GOLDEN = Path(__file__).with_name("golden") / "mission_alerts.json"
SCHEMA = Path(__file__).resolve().parents[3] / "protocol" / "storage" / "schema.sql"


class Crash(BaseException):
    """The state process dies; `transaction` sees it like a kill and nothing is committed."""


class CrashingState(State):
    """`State`, except that an armed instance dies inside its next tracker write."""

    armed = False

    def _tracker_change(self, dev: int, now: int) -> None:
        super()._tracker_change(dev, now)
        if self.armed:
            raise Crash


def payload_for(packet: bytes, received_at_ms: int, relay: int | None) -> Payload:
    """What ingest publishes for an authenticated packet (spec 3.4, step 7; decision 0014)."""
    p = decode_packet(packet, vectors.test_key(packet[2]), vectors.NET_ID)
    h, b = p.header, p.body
    if isinstance(b, StatusBody):
        body = {
            "fix_time": b.fix_time,
            "lat_e7": b.lat_e7,
            "lon_e7": b.lon_e7,
            "speed_cms": b.speed_cms,
            "hdop_x10": b.hdop_x10,
            "sats": b.sats,
            "battery_mv": b.battery_mv,
            "flags": int(b.flags),
        }
    else:
        assert isinstance(b, UrgentBody)
        body = {
            "event_id": b.event_id,
            "attempt": b.attempt,
            "fix_time": b.fix_time,
            "lat_e7": b.lat_e7,
            "lon_e7": b.lon_e7,
            "flags": int(b.flags),
        }
    payload = uplink(
        h.type, h.src, h.counter, received_at_ms, body, hop_count=int(relay is not None)
    )
    payload["link"]["last_hop"] = relay if relay is not None else h.src
    return payload


class BusDriver:
    """The isolated driver: an ingest double, the in-memory broker, and the state service."""

    def __init__(self, srig: StateRig) -> None:
        self.srig = srig
        self.statuses: list[Payload] = []
        self.acks: list[list[Any]] = []
        self.forged = 0
        self.crashes = 0
        srig.ingest_bus.subscribe(DOWN_EVENT_ACK, self._on_ack)
        srig.restart(CrashingState)

    def _on_ack(self, message: Message) -> None:
        p = message.payload
        self.acks.append(
            [self.srig.clock() - START_MS, p["msg_key"], p["event_type"], p["event_id"]]
        )

    def now(self, t_s: int) -> None:
        self.srig.clock.now = START_MS + t_s * 1000

    def transmit(self, packet: bytes, relay: int | None) -> None:
        payload = payload_for(packet, self.srig.clock(), relay)
        try:
            self.srig.publish(payload)
        except Crash:
            # Not acknowledged to the broker, so it is delivered again after the restart.
            self.crashes += 1
            self.srig.restart(CrashingState)
            self.srig.redeliver(payload)
        if payload["type"] == "STATUS":
            self.statuses.append(payload)

    def inject_invalid(self, rng: random.Random) -> None:
        """Messages the state service must reject or ignore: a forgery ingest never accepted, an
        unknown tracker, a mismatched `msg_key`, or a status the broker delivers twice."""
        self.forged += 1
        choice = rng.randrange(4)
        if choice >= 2 and not self.statuses:
            choice = 0
        if choice in (0, 1):
            dev = rng.choice([1, 2, 3]) if choice == 0 else 9
            body = {
                "fix_time": START_S,
                "lat_e7": 410_000_000,
                "lon_e7": -730_000_000,
                "speed_cms": 0,
                "hdop_x10": 9,
                "sats": 10,
                "battery_mv": 3000,
                "flags": int(StatusFlag.FIX_VALID),
            }
            forged = uplink(
                MsgType.STATUS,
                dev,
                1_000_000 + self.forged,
                self.srig.clock(),
                body,
            )
            self.srig.publish(forged, commit=False)
        elif choice == 2:
            original = rng.choice(self.statuses)
            mismatched = {
                **original,
                "msg_key": f"{original['dev_id']}:3:{original['counter'] + 1}",
            }
            self.srig.publish(mismatched, commit=False)
        else:
            self.srig.redeliver(rng.choice(self.statuses))

    def fence(self, ring: list[tuple[float, float]], ident: int | None, name: str) -> int:
        return self.srig.fence(ring, ident, name)

    def delete_fence(self, ident: int) -> None:
        self.srig.delete_fence(ident)

    def tick(self) -> None:
        try:
            self.srig.state.tick()
        except Crash:
            self.crashes += 1
            self.srig.restart(CrashingState)
            self.srig.state.tick()  # the restarted service ticks again

    def restart(self, crash: bool) -> None:
        if crash:
            state = self.srig.state
            assert isinstance(state, CrashingState)
            state.armed = True
        else:
            self.srig.restart(CrashingState)


def run_mission(db_path: Path, restarts: dict[int, bool] | None = None) -> dict[str, Any]:
    migrate(db_path)
    srig = StateRig(db_path)
    try:
        driver = BusDriver(srig)
        Mission(driver, restarts=restarts or {}).run()
        assert driver.forged > 20, "the mission injected invalid traffic"
        return {
            "alerts": alert_log(srig.db),
            "event_ack_requests": driver.acks,
            "tables": state_tables(srig.db),
            "crashes": driver.crashes,
        }
    finally:
        srig.close()


def golden_text(outcome: dict[str, Any]) -> str:
    """One alert or request per line, so a review reads the log top to bottom."""
    alerts = ",\n".join("    " + json.dumps(a) for a in outcome["alerts"])
    acks = ",\n".join("    " + json.dumps(a) for a in outcome["event_ack_requests"])
    return f'{{\n  "alerts": [\n{alerts}\n  ],\n  "event_ack_requests": [\n{acks}\n  ]\n}}\n'


@pytest.fixture(scope="module")
def plain(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    return run_mission(tmp_path_factory.mktemp("mission") / "fireteam.db")


@pytest.mark.phase6
@pytest.mark.req("P6-G1")
@pytest.mark.req("P6-R09")
@pytest.mark.decision("0005")
@pytest.mark.decision("0011")
@pytest.mark.decision("0012")
@pytest.mark.decision("0015")
def test_mission_alert_log_equals_the_reviewed_golden_file(plain: dict[str, Any]) -> None:
    text = golden_text(plain)
    if os.environ.get("FL_UPDATE_GOLDEN") == "1":
        GOLDEN.parent.mkdir(exist_ok=True)
        GOLDEN.write_text(text)
    assert text == GOLDEN.read_text(), "alert log differs from the reviewed golden file"


@pytest.mark.phase6
@pytest.mark.req("P6-G1")
@pytest.mark.req("P6-R09")
def test_mission_touches_every_rule(plain: dict[str, Any]) -> None:
    """What the golden file was reviewed for, checked independently of it."""
    alerts = plain["alerts"]
    kinds = {a["kind"] for a in alerts}
    assert kinds == {"sos", "man_down", "comms_loss", "geofence_enter", "geofence_exit"}
    # One alert per logical event, an acknowledgment request for every copy received.
    urgent = [(a["dev"], a["event_id"]) for a in alerts if a["kind"] in ("sos", "man_down")]
    assert urgent == [(1, 0xFFFF), (3, 1), (1, 1), (2, 1), (1, 0xFFFF)]
    assert len(plain["event_ack_requests"]) == 4 + 4 + 2 + 5 + 3
    assert all(a["cleared_ms"] is not None for a in alerts if a["kind"] in ("sos", "man_down"))
    # Communications loss at both cadences, cleared by fresh traffic, plus one still active.
    tables = plain["tables"]
    comms = [a for a in alerts if a["kind"] == "comms_loss"]
    assert [a["dev"] for a in comms] == [1, 1, 3, 3]
    assert [a["cleared_ms"] is None for a in comms] == [False, False, False, True]
    # Geofences: convex, concave, edited, drawn around a tracker, deleted.
    fences = [(a["kind"], a["dev"], a["fence"]) for a in alerts if a["fence"]]
    assert ("geofence_exit", 1, "Rally") in fences
    assert ("geofence_enter", 1, "Compound") in fences
    assert ("geofence_exit", 1, "Compound") in fences
    assert ("geofence_enter", 2, "Rally") in fences
    # The checkpoint was drawn around T2: its first alert for T2 is the exit, not an entry.
    assert [f[0] for f in fences if f[1:] == (2, "Checkpoint")] == [
        "geofence_exit",
        "geofence_enter",
    ]
    # T1 started inside the rally fence (first fix): its first rally alert is the exit.
    assert [f[0] for f in fences if f[1:] == (1, "Rally")] == ["geofence_exit"]
    # The rally fence was edited away from T2 at 70:00 without an alert; T2 re-entered it.
    edit = [a for a in alerts if a["fence"] == "Rally" and a["dev"] == 2]
    assert [a["raised_ms"] > 4_200_000 for a in edit] == [False, True]
    # The compound fence was deleted at 95:00: no alert for it afterwards.
    assert all(a["raised_ms"] < 5_700_000 for a in alerts if a["fence"] == "Compound")
    # T1 stood on the compound's boundary from 25:00 to 26:40 and was inside (no exit).
    assert not [
        a for a in alerts if a["fence"] == "Compound" and 1_500_000 <= a["raised_ms"] < 1_600_000
    ]
    # A late sample reached the trail behind a newer one.
    trail = [r for r in tables["trail_points"] if r[0] == 3]
    late = [a for a, b in pairwise(trail) if a[4] > b[4]]  # fix order differs from arrival
    assert late, "T3's late relayed status was inserted behind a newer sample"
    # T3 stopped at 20:00: still statuses more than 35 s apart raised nothing (cadence change).
    still = [r[4] - START_MS for r in trail if 1_200_000 <= r[4] - START_MS < 1_800_000]
    assert max(b - a for a, b in pairwise(still)) > 35_000
    assert not [a for a in comms if a["dev"] == 3 and a["raised_ms"] < 6_000_000]
    assert MISSION_S == 7200


@pytest.mark.phase6
@pytest.mark.req("P6-G1")
@pytest.mark.req("P6-R08")
@pytest.mark.req("P6-R09")
@pytest.mark.decision("0013")
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_mission_with_restarts_at_random_points_ends_in_the_same_final_state(
    tmp_path: Path, plain: dict[str, Any], seed: int
) -> None:
    points = restart_points(seed)
    assert any(points.values())
    assert not all(points.values())
    restarted = run_mission(tmp_path / "fireteam.db", points)
    assert restarted["crashes"] == sum(points.values()), "every armed crash hit a transaction"
    assert restarted["tables"] == plain["tables"]
    assert restarted["alerts"] == plain["alerts"]
    assert restarted["event_ack_requests"] == plain["event_ack_requests"]


# Gate item 4: stored rows match the decided schema ---------------------------------------------


@pytest.fixture(scope="module")
def mission_db(tmp_path_factory: pytest.TempPathFactory) -> Iterator[sqlite3.Connection]:
    path = tmp_path_factory.mktemp("conformance") / "fireteam.db"
    run_mission(path)
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    yield db
    db.close()


def _reference() -> sqlite3.Connection:
    db = sqlite3.connect(":memory:", autocommit=True)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.executescript(SCHEMA.read_text())
    return db


def _columns(db: sqlite3.Connection, table: str) -> list[tuple[Any, ...]]:
    return [tuple(r) for r in db.execute(f"PRAGMA table_xinfo({table})")]


def _indexes(db: sqlite3.Connection, table: str) -> set[tuple[Any, ...]]:
    return {
        (r["name"], r["unique"], r["partial"]) for r in db.execute(f"PRAGMA index_list({table})")
    }


STATE_OWNED = ("trackers", "trail_points", "urgent_events", "alerts", "geofence_membership")
ORDER = ("devices", "geofences", *STATE_OWNED, "changes")


@pytest.mark.phase6
@pytest.mark.req("P6-G4")
@pytest.mark.req("P6-R09")
@pytest.mark.decision("0015")
def test_stored_rows_match_the_decided_schema(mission_db: sqlite3.Connection) -> None:
    """Every row the mission stored, re-inserted into `protocol/storage/schema.sql` exactly as
    written, passes its STRICT types, checks, foreign keys, and unique indexes."""
    ref = _reference()
    for table in ORDER:
        assert _columns(mission_db, table) == _columns(ref, table), table
        assert _indexes(mission_db, table) == _indexes(ref, table), table
    assert mission_db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert mission_db.execute("PRAGMA foreign_key_check").fetchall() == []
    for table in ORDER:
        rows = mission_db.execute(f"SELECT * FROM {table}").fetchall()
        assert rows or table == "geofences" or table == "devices", table
        marks = ",".join("?" * len(rows[0].keys())) if rows else ""
        for row in rows:
            ref.execute(f"INSERT INTO {table} VALUES ({marks})", tuple(row))
    ref.close()


@pytest.mark.phase6
@pytest.mark.req("P6-G4")
@pytest.mark.req("P6-R09")
@pytest.mark.decision("0011")
@pytest.mark.decision("0012")
@pytest.mark.decision("0015")
def test_stored_rows_keep_the_decided_invariants(mission_db: sqlite3.Connection) -> None:
    db = mission_db
    for a in db.execute("SELECT * FROM alerts"):
        if a["kind"] in ("geofence_enter", "geofence_exit"):  # events, never active (0015)
            assert a["cleared_at_ms"] == a["raised_at_ms"]
            assert a["geofence_id"] is not None
            assert a["event_id"] is None
        elif a["kind"] in ("sos", "man_down"):  # tied to one logical event (0011)
            event = db.execute(
                "SELECT event_type FROM urgent_events WHERE dev_id=? AND key_ver=? AND event_id=?",
                (a["dev_id"], a["key_ver"], a["event_id"]),
            ).fetchone()
            assert event is not None
            assert event[0].lower() == a["kind"]
            assert a["geofence_id"] is None
        else:
            assert (a["event_id"], a["geofence_id"]) == (None, None)
    for e in db.execute("SELECT * FROM urgent_events"):
        assert e["first_counter"] <= e["last_counter"]
        assert e["copies"] >= 1
        assert e["first_received_at_ms"] <= e["last_received_at_ms"]
    for t in db.execute("SELECT * FROM trackers"):  # the marker is the newest sample (0012)
        newest = db.execute(
            "SELECT max(fix_time) FROM trail_points WHERE dev_id = ?", (t["dev_id"],)
        ).fetchone()[0]
        assert t["fix_time"] == newest
        assert tuple(
            db.execute(
                "SELECT lat_e7, lon_e7 FROM trail_points WHERE dev_id = ? AND fix_time = ?",
                (t["dev_id"], newest),
            ).fetchone()
        ) == (t["lat_e7"], t["lon_e7"])
    for m in db.execute("SELECT * FROM geofence_membership"):  # computed from the marker
        t = db.execute("SELECT fix_time FROM trackers WHERE dev_id = ?", (m["dev_id"],)).fetchone()
        f = db.execute(
            "SELECT version, deleted_at_ms FROM geofences WHERE geofence_id = ?",
            (m["geofence_id"],),
        ).fetchone()
        assert m["fix_time"] == t[0]
        assert m["geofence_version"] == f[0]
        assert f[1] is None, "a deleted fence keeps no membership"


@pytest.mark.phase6
@pytest.mark.req("P6-G4")
@pytest.mark.req("P6-R09")
@pytest.mark.decision("0013")
@pytest.mark.decision("0016")
def test_change_log_carries_the_display_shape_of_every_stored_row(
    mission_db: sqlite3.Connection,
) -> None:
    db = mission_db
    latest: dict[tuple[str, str], Any] = {}
    for c in db.execute("SELECT * FROM changes ORDER BY seq"):
        latest[c["entity"], c["entity_key"]] = json.loads(c["data"])
    for t in db.execute("SELECT * FROM trackers"):
        assert latest["tracker", str(t["dev_id"])] == views.tracker(t)
    for a in db.execute("SELECT * FROM alerts"):
        assert latest["alert", str(a["alert_id"])] == views.alert(a)
    for p in db.execute("SELECT * FROM trail_points"):
        change = latest["trail_point", f"{p['dev_id']}:{p['fix_time']}"]
        assert change == {"dev_id": p["dev_id"], "point": views.trail_point(p)}
