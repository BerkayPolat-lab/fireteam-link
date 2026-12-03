"""Last-seen, battery, motion mode, and no-fix updates (plan Phase 6, milestones 1 and 3).

Every test feeds schema-valid bus messages into the state service through the bus double, with
a fake clock and a temporary database.
"""

from collections.abc import Callable
from typing import Any

import pytest

from fireteam_link.bus import Message
from fireteam_link.bus.base import Payload
from fireteam_link.bus.topics import UP_STATUS, UP_URGENT
from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.storage import transaction, views
from tests.state.harness import StateRig, rectangle, state_tables, uplink

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

FIX = Fix(1_794_787_195, 405_000_000, -740_000_000, 140, 9, 10)


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0015")
def test_status_refreshes_last_seen_battery_and_motion_mode(srig: StateRig) -> None:
    start = srig.clock()
    srig.status(1, FIX, moving=True, battery_mv=3900)
    row = srig.tracker(1)
    assert (row["last_seen_at_ms"], row["battery_mv"], row["moving"]) == (start, 3900, 1)

    srig.clock.advance(10_000)
    srig.status(1, FIX, moving=False, battery_mv=3850)
    row = srig.tracker(1)
    assert (row["last_seen_at_ms"], row["battery_mv"], row["moving"]) == (start + 10_000, 3850, 0)
    assert views.tracker(row)["battery_v"] == 3.85
    assert srig.changes("tracker")[-1]["moving"] is False


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0012")
@pytest.mark.decision("0015")
@pytest.mark.parametrize("kind", [MsgType.SOS, MsgType.MAN_DOWN])
def test_urgent_copies_and_late_statuses_refresh_last_seen_too(
    srig: StateRig, kind: MsgType
) -> None:
    """Any accepted message refreshes last-seen; battery and motion follow the newest counter."""
    srig.status(1, FIX, moving=True, battery_mv=3900, counter=10)
    srig.clock.advance(4_000)
    srig.urgent(1, kind, 5, FIX, counter=11)
    assert srig.tracker(1)["last_seen_at_ms"] == srig.clock()
    assert srig.tracker(1)["battery_mv"] == 3900  # an urgent body carries no battery

    srig.clock.advance(3_000)
    srig.status(1, FIX, moving=False, battery_mv=3100, counter=9)  # late, relayed
    row = srig.tracker(1)
    assert row["last_seen_at_ms"] == srig.clock()
    assert (row["battery_mv"], row["last_counter"]) == (3900, 11)


def _baseline(srig: StateRig) -> None:
    srig.status(1, FIX, moving=True)
    srig.urgent(1, MsgType.SOS, 3, FIX)
    srig.clock.advance(1_000)


def _valid(srig: StateRig, kind: MsgType = MsgType.STATUS, dev: int = 1) -> Payload:
    body: dict[str, int] = (
        {
            "fix_time": FIX.fix_time + 5,
            "lat_e7": 410_000_000,
            "lon_e7": -730_000_000,
            "speed_cms": 0,
            "hdop_x10": 9,
            "sats": 10,
            "battery_mv": 3000,
            "flags": int(StatusFlag.FIX_VALID),
        }
        if kind is MsgType.STATUS
        else {
            "event_id": 9,
            "attempt": 1,
            "fix_time": FIX.fix_time + 5,
            "lat_e7": 410_000_000,
            "lon_e7": -730_000_000,
            "flags": int(StatusFlag.SOS_ACTIVE),
        }
    )
    return uplink(kind, dev, 1000, srig.clock(), body)


def _topic(payload: Payload) -> str:
    spec = UP_STATUS if payload["type"] == "STATUS" else UP_URGENT
    return spec.topic(dev=payload["dev_id"])


def _set(path: str, value: Any) -> Callable[[Payload], None]:
    def change(p: Payload) -> None:
        target = p
        *parents, leaf = path.split(".")
        for key in parents:
            target = target[key]
        if value is None:
            del target[leaf]
        else:
            target[leaf] = value

    return change


# (case, message type, how the message differs, whether ingest committed the packet)
REJECTED: list[tuple[str, MsgType, Callable[[Payload], None], bool]] = [
    ("wrong schema", MsgType.STATUS, _set("schema", "fl.up.status/2"), True),
    ("urgent on the status schema", MsgType.SOS, _set("schema", "fl.up.status/1"), True),
    ("command-ack type", MsgType.STATUS, _set("type", "COMMAND_ACK"), True),
    ("body not an object", MsgType.STATUS, _set("body", [1, 2]), True),
    ("counter not an integer", MsgType.STATUS, _set("counter", "1000"), True),
    ("dev_id a boolean", MsgType.STATUS, _set("dev_id", True), True),
    ("msg_key mismatch", MsgType.STATUS, _set("msg_key", "1:3:999"), True),
    ("missing battery", MsgType.STATUS, _set("body.battery_mv", None), True),
    ("float latitude", MsgType.STATUS, _set("body.lat_e7", 41.0), True),
    ("missing event_id", MsgType.SOS, _set("body.event_id", None), True),
    ("never authenticated by ingest", MsgType.STATUS, lambda p: None, False),
    ("urgent never authenticated", MsgType.SOS, lambda p: None, False),
    ("receive time differs from ingest", MsgType.STATUS, _set("received_at_ms", 1), True),
]


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0014")
@pytest.mark.decision("0015")
@pytest.mark.parametrize(
    ("case", "kind", "change", "committed"), REJECTED, ids=[r[0] for r in REJECTED]
)
def test_rejected_message_changes_nothing(
    srig: StateRig,
    case: str,
    kind: MsgType,
    change: Callable[[Payload], None],
    committed: bool,
) -> None:
    _baseline(srig)
    payload = _valid(srig, kind)
    if committed:
        srig.commit_packet(payload)
    before = state_tables(srig.db)
    published = len(srig.broker.published)
    change(payload)
    srig.state.uplink(Message(_topic(_valid(srig, kind)), payload, 1, False))
    assert state_tables(srig.db) == before, case
    assert len(srig.broker.published) == published, "no acknowledgment request, no commit hint"


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0014")
def test_message_on_another_trackers_topic_changes_nothing(srig: StateRig) -> None:
    _baseline(srig)
    payload = _valid(srig)
    srig.commit_packet(payload)
    before = state_tables(srig.db)
    srig.state.uplink(Message(UP_STATUS.topic(dev=2), payload, 1, False))
    assert state_tables(srig.db) == before


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0015")
@pytest.mark.parametrize("case", ["disabled", "old key_ver", "unknown device", "wrong type"])
def test_messages_ingest_would_not_accept_now_change_nothing(srig: StateRig, case: str) -> None:
    """The device is disabled, re-keyed, or unknown, or the committed packet is another type,
    so the message is not an accepted message for this tracker."""
    _baseline(srig)
    payload = _valid(srig, dev=9 if case == "unknown device" else 1)
    if case == "wrong type":
        srig.commit_packet({**payload, "type": "SOS"})
    elif case != "unknown device":  # an unknown device can have no packets row at all
        srig.commit_packet(payload)
        with transaction(srig.ingest_db):
            if case == "disabled":
                srig.ingest_db.execute("UPDATE devices SET enabled = 0 WHERE dev_id = 1")
            else:
                srig.ingest_db.execute("UPDATE devices SET key_ver = 4 WHERE dev_id = 1")
    before = state_tables(srig.db)
    srig.state.uplink(Message(_topic(payload), payload, 1, False))
    assert state_tables(srig.db) == before


@pytest.mark.req("P6-R01")
@pytest.mark.decision("0014")
def test_redelivered_status_changes_nothing(srig: StateRig) -> None:
    """QoS 1 may deliver a message twice; the second copy is accepted but has no new effect."""
    payload = srig.status(1, FIX, moving=True)
    srig.clock.advance(1_000)
    srig.status(1, Fix(FIX.fix_time + 1, FIX.lat_e7 + 10, FIX.lon_e7), moving=True)
    before = state_tables(srig.db)
    srig.redeliver(payload)
    assert state_tables(srig.db) == before


@pytest.mark.req("P6-R03")
@pytest.mark.decision("0012")
def test_no_fix_status_keeps_position_and_updates_fix_state_and_last_seen(srig: StateRig) -> None:
    fence = srig.fence(rectangle(-74.001, 40.499, -73.999, 40.501))
    srig.status(1, FIX, moving=True, battery_mv=3900)
    before = srig.tracker(1)
    trail = srig.trail(1)
    membership = dict(srig.membership(fence, 1) or {})
    assert views.tracker(before)["fix"]["valid"] is True

    srig.clock.advance(10_000)
    srig.status(1, None, moving=True, battery_mv=3880)
    after = srig.tracker(1)
    position = ("fix_time", "lat_e7", "lon_e7", "speed_cms", "hdop_x10", "sats")
    assert [after[c] for c in position] == [before[c] for c in position]
    assert after["last_seen_at_ms"] == srig.clock()
    assert after["flags"] & StatusFlag.FIX_VALID == 0
    assert after["battery_mv"] == 3880
    view = views.tracker(after)
    assert view["fix"] is not None
    assert (view["fix"]["valid"], view["fix"]["lat"], view["fix"]["lon"]) == (False, 40.5, -74.0)
    assert srig.changes("tracker")[-1] == view, "the dashboard is told the fix state changed"
    assert srig.trail(1) == trail
    assert dict(srig.membership(fence, 1) or {}) == membership
    assert not srig.alerts()


@pytest.mark.req("P6-R03")
@pytest.mark.decision("0012")
@pytest.mark.parametrize("kind", [MsgType.SOS, MsgType.MAN_DOWN])
def test_urgent_without_a_fix_keeps_position(srig: StateRig, kind: MsgType) -> None:
    srig.status(1, FIX, moving=True)
    position = [srig.tracker(1)[c] for c in ("fix_time", "lat_e7", "lon_e7")]
    srig.clock.advance(2_000)
    srig.urgent(1, kind, 1, None)
    row = srig.tracker(1)
    assert [row[c] for c in ("fix_time", "lat_e7", "lon_e7")] == position
    assert row["last_seen_at_ms"] == srig.clock()
    assert srig.trail(1) == [(FIX.fix_time, FIX.lat_e7, FIX.lon_e7)]
    alert = srig.alerts()[0]
    assert (alert["fix_time"], alert["lat_e7"], alert["lon_e7"]) == (None, None, None)


@pytest.mark.req("P6-R03")
@pytest.mark.decision("0012")
def test_first_messages_without_a_fix_create_a_tracker_without_a_position(srig: StateRig) -> None:
    srig.status(2, None, battery_mv=3700)
    row = srig.tracker(2)
    assert (row["fix_time"], row["lat_e7"], row["battery_mv"]) == (None, None, 3700)
    assert views.tracker(row)["fix"] is None
    assert srig.trail(2) == []


@pytest.mark.req("P6-R01")
def test_every_accepted_change_is_announced_after_commit(srig: StateRig) -> None:
    srig.status(1, FIX, moving=True)
    hints = srig.hints()
    assert len(hints) == 1
    seq = srig.db.execute("SELECT max(seq) FROM changes").fetchone()[0]
    assert hints[0].payload == {"schema": "fl.notify.commit/1", "service": "state", "seq": seq}
