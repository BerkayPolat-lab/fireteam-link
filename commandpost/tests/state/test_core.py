"""State writer integration with real authenticated ingest and recorded fake hardware."""

from contextlib import closing

import pytest

from fireteam_link.api.core import ApiStore
from fireteam_link.api.models import GeofenceIn
from fireteam_link.bus.topics import DOWN_EVENT_ACK, UP_STATUS, UP_URGENT
from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import EVENT_RETRY_HORIZON_MS, MsgType
from fireteam_link.protocol.ordering import comms_loss_threshold_ms
from fireteam_link.state.core import State
from fireteam_link.storage import connect
from tests.ingest.conftest import Rig

pytestmark = [pytest.mark.phase6, pytest.mark.phase10, pytest.mark.req("P6-R09")]


@pytest.mark.req("P6-R02")
@pytest.mark.req("P6-R03")
@pytest.mark.req("P6-R05")
@pytest.mark.decision("0012")
def test_ingest_moves_marker_orders_trail_and_preserves_last_fix(linked: Rig) -> None:
    tracker = linked.tracker(1)
    with closing(connect(linked.db_path, "state")) as db:
        state = State(db, linked.broker.client("state"), linked.clock)
        state.bus.subscribe(UP_STATUS, state.uplink)
        latest = linked.clock() // 1000
        linked.send(tracker.status(Fix(latest, 400_000_000, -730_000_000), moving=True))
        linked.send(tracker.status(Fix(latest - 1, 410_000_000, -730_000_000), moving=True))
        linked.send(tracker.status(moving=True))
        row = db.execute("SELECT * FROM trackers WHERE dev_id=1").fetchone()
        assert (row["fix_time"], row["lat_e7"], row["flags"] & 1) == (latest, 400_000_000, 0)
        assert [
            r[0] for r in db.execute("SELECT fix_time FROM trail_points ORDER BY fix_time")
        ] == [
            latest - 1,
            latest,
        ]
        linked.clock.advance(comms_loss_threshold_ms(True) - 1)
        state.tick()
        assert not db.execute("SELECT * FROM alerts").fetchall()
        linked.clock.advance(1)
        state.tick()
        state.tick()
        linked.send(tracker.status(moving=True))
        row = db.execute("SELECT * FROM alerts").fetchone()
        assert row["kind"] == "comms_loss"
        assert row["cleared_at_ms"] == linked.clock()


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0045")
@pytest.mark.parametrize(("kind", "label"), [(MsgType.SOS, "sos"), (MsgType.MAN_DOWN, "man_down")])
def test_urgent_retries_ack_and_event_id_reuse_preserves_history(
    linked: Rig,
    kind: MsgType,
    label: str,
) -> None:
    tracker = linked.tracker(1)
    with closing(connect(linked.db_path, "state")) as db:
        state = State(db, linked.broker.client("state"), linked.clock)
        state.bus.subscribe(UP_STATUS, state.uplink)
        state.bus.subscribe(UP_URGENT, state.uplink)
        event = tracker.start_event(kind)
        linked.send(tracker.urgent_attempt(kind))
        linked.send(tracker.urgent_attempt(kind))
        acks = linked.broker.on(DOWN_EVENT_ACK.filter)
        assert len(acks) == 2
        assert tracker.events[kind].acked
        assert db.execute("SELECT count(*) FROM alerts").fetchone()[0] == 1
        assert db.execute("SELECT copies FROM urgent_events").fetchone()[0] == 2
        tracker.clear(kind)
        linked.send(tracker.status())
        assert db.execute("SELECT cleared_at_ms FROM alerts").fetchone()[0] == linked.clock()
        linked.clock.advance(EVENT_RETRY_HORIZON_MS)
        tracker.next_event_id = event
        tracker.start_event(kind)
        linked.send(tracker.urgent_attempt(kind))
        alerts = db.execute("SELECT kind, event_id, cleared_at_ms FROM alerts ORDER BY alert_id")
        assert [(r[0], r[1], r[2] is None) for r in alerts] == [
            (label, event, False),
            (label, event, True),
        ]


@pytest.mark.req("P6-R06")
@pytest.mark.req("P6-R07")
@pytest.mark.decision("0012")
def test_fence_baseline_boundary_and_edit_do_not_raise_spurious_events(linked: Rig) -> None:
    tracker = linked.tracker(1)
    ring = [[-74.0, 40.0], [-73.999, 40.0], [-73.999, 40.001], [-74.0, 40.001], [-74.0, 40.0]]
    body = GeofenceIn.model_validate(
        {"name": "Bench zone", "polygon": {"type": "Polygon", "coordinates": [ring]}}
    )
    with (
        closing(connect(linked.db_path, "state")) as db,
        closing(connect(linked.db_path, "api")) as api,
    ):
        state = State(db, linked.broker.client("state"), linked.clock)
        state.bus.subscribe(UP_STATUS, state.uplink)
        store = ApiStore(api, linked.clock)
        fence, _ = store.fence(body)
        start = linked.clock() // 1000
        linked.send(tracker.status(Fix(start, 400_000_000, -740_000_000)))
        assert db.execute("SELECT inside FROM geofence_membership").fetchone()[0] == 1
        linked.send(tracker.status(Fix(start + 1, 410_000_000, -740_000_000)))
        state.geofences()
        store.fence(body, fence["geofence_id"])
        state.geofences()
        linked.send(tracker.status(Fix(start + 2, 400_000_000, -740_000_000)))
        assert [r[0] for r in db.execute("SELECT kind FROM alerts ORDER BY alert_id")] == [
            "geofence_exit",
            "geofence_enter",
        ]
