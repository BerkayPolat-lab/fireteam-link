"""SOS and man-down events: one alert per logical event, one acknowledgment request per copy
(plan Phase 6, milestone 4; decisions 0011 and 0045)."""

import json
from pathlib import Path

import pytest

from fireteam_link.bus import Message
from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import EVENT_RETRY_HORIZON_MS, MsgType, StatusFlag
from fireteam_link.protocol.counters import advance_event_id
from fireteam_link.protocol.ids import UrgentEventRegistry, UrgentVerdict
from fireteam_link.storage import transaction
from tests.ingest.conftest import assert_valid
from tests.state.harness import KEY_VER, StateRig

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

FIX = Fix(1_794_787_195, 405_000_000, -740_000_000)
KINDS = [(MsgType.SOS, "sos"), (MsgType.MAN_DOWN, "man_down")]
ACTIVE = {MsgType.SOS: StatusFlag.SOS_ACTIVE, MsgType.MAN_DOWN: StatusFlag.MAN_DOWN_ACTIVE}


def _requests(srig: StateRig) -> list[Message]:
    for message in srig.ack_requests:
        assert_valid(message)
        assert message.topic == f"fl/v1/down/event-ack/{message.payload['dev_id']}"
        assert (message.qos, message.retain, message.expiry_s) == (1, False, 10)
    return srig.ack_requests


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0014")
@pytest.mark.parametrize(("kind", "label"), KINDS)
def test_repeated_copies_give_one_alert_and_an_ack_request_for_every_copy(
    srig: StateRig, kind: MsgType, label: str
) -> None:
    """Five attempts (counters 41 to 45) with the backoff of spec 8; attempt 3 is heard only
    through a relay and arrives last, and the broker delivers attempt 5 twice."""
    srig.status(2, FIX, moving=True, counter=40)
    copies = []
    for attempt, wait in enumerate((0, 2_000, 4_000, 8_000, 15_000), start=1):
        srig.clock.advance(wait)
        if attempt != 3:
            copies.append(srig.urgent(2, kind, 77, FIX, counter=40 + attempt, attempt=attempt))
    srig.clock.advance(500)
    late = srig.urgent(2, kind, 77, FIX, counter=43, attempt=3, hop_count=1)
    srig.redeliver(copies[-1])

    alerts = srig.alerts()
    assert [(a["kind"], a["event_id"], a["key_ver"], a["cleared_at_ms"]) for a in alerts] == [
        (label, 77, KEY_VER, None)
    ]
    event = srig.db.execute("SELECT * FROM urgent_events").fetchone()
    assert (event["event_type"], event["first_counter"], event["last_counter"]) == (
        kind.name,
        41,
        45,
    )

    requests = _requests(srig)
    sent = [*copies, late, copies[-1]]
    assert len(sent) == 6
    assert [r.payload["msg_key"] for r in requests] == [c["msg_key"] for c in sent]
    for request in requests:
        assert (request.payload["event_id"], request.payload["event_type"]) == (77, kind.name)
        assert (request.payload["dev_id"], request.payload["key_ver"]) == (2, KEY_VER)


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0045")
@pytest.mark.parametrize(("kind", "label"), KINDS)
def test_new_event_after_id_wrap_is_recorded_as_new(
    srig: StateRig, kind: MsgType, label: str
) -> None:
    """IDs run 65535 then 1; when an ID comes round again it is a new event, not a retry."""
    assert advance_event_id(0xFFFF, 1) == 1
    srig.status(1, FIX, counter=10)
    srig.urgent(1, kind, 0xFFFF, FIX, counter=11)
    srig.clock.advance(3_000)
    srig.status(1, FIX, counter=12)  # the wearer clears it
    srig.clock.advance(60_000)
    srig.urgent(1, kind, 1, FIX, counter=13)  # the next ID after the wrap
    srig.clock.advance(3_000)
    srig.status(1, FIX, counter=14)
    srig.clock.advance(EVENT_RETRY_HORIZON_MS)
    srig.urgent(1, kind, 0xFFFF, FIX, counter=15)  # 0xFFFF again, a full sequence later

    alerts = srig.alerts()
    assert [(a["kind"], a["event_id"], a["cleared_at_ms"] is None) for a in alerts] == [
        (label, 0xFFFF, False),
        (label, 1, False),
        (label, 0xFFFF, True),
    ]
    event = srig.db.execute("SELECT * FROM urgent_events WHERE event_id = 65535").fetchone()
    assert (event["first_counter"], event["last_counter"], event["copies"]) == (15, 15, 1)
    assert len(_requests(srig)) == 3


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.parametrize(
    ("gap_ms", "verdict"),
    [
        (EVENT_RETRY_HORIZON_MS - 1, UrgentVerdict.RETRY),
        (EVENT_RETRY_HORIZON_MS, UrgentVerdict.NEW_EVENT),
    ],
)
def test_recency_rule_matches_the_reference_at_the_horizon(
    srig: StateRig, gap_ms: int, verdict: UrgentVerdict
) -> None:
    registry = UrgentEventRegistry()
    registry.record(1, KEY_VER, 9, MsgType.SOS, srig.clock())
    srig.urgent(1, MsgType.SOS, 9, FIX, counter=1)
    srig.clock.advance(gap_ms)
    expected = registry.record(1, KEY_VER, 9, MsgType.SOS, srig.clock())
    assert expected is verdict
    srig.urgent(1, MsgType.SOS, 9, FIX, counter=2)
    alerts = srig.alerts("sos")
    assert len(alerts) == (2 if verdict is UrgentVerdict.NEW_EVENT else 1)
    assert len(_requests(srig)) == 2


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0045")
def test_reused_id_while_the_old_alert_is_still_active_keeps_one_active_alert(
    srig: StateRig,
) -> None:
    """The old alert was never cleared (no newer status arrived); the new event supersedes it, so
    one active alert per device, key version, and event ID remains (decision 0045)."""
    srig.urgent(1, MsgType.SOS, 5, FIX, counter=1)
    srig.clock.advance(EVENT_RETRY_HORIZON_MS + 1)
    srig.urgent(1, MsgType.SOS, 5, FIX, counter=2)
    alerts = srig.alerts()
    assert [(a["event_id"], a["cleared_at_ms"]) for a in alerts] == [
        (5, srig.clock()),
        (5, None),
    ]
    assert srig.changes("alert")[-2]["cleared_at_ms"] == srig.clock()


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0015")
@pytest.mark.parametrize(("kind", "label"), KINDS)
def test_alert_clears_only_on_a_newer_status_without_the_active_flag(
    srig: StateRig, kind: MsgType, label: str
) -> None:
    srig.urgent(3, kind, 4, FIX, counter=20)
    srig.urgent(3, kind, 4, FIX, counter=22)
    srig.status(3, FIX, counter=21)  # sent between the copies, delivered late
    srig.status(3, FIX, flags=ACTIVE[kind], counter=23)  # still active
    assert srig.alerts(label)[0]["cleared_at_ms"] is None
    srig.clock.advance(3_000)
    srig.status(3, FIX, counter=24)
    assert srig.alerts(label)[0]["cleared_at_ms"] == srig.clock()
    assert srig.changes("alert")[-1]["cleared_at_ms"] == srig.clock()


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0015")
def test_a_status_under_a_new_key_clears_an_alert_raised_under_the_old_key(
    srig: StateRig,
) -> None:
    srig.urgent(1, MsgType.SOS, 4, FIX, counter=900)
    with transaction(srig.ingest_db):  # re-provisioned: counters restart under key_ver + 1
        srig.ingest_db.execute("UPDATE devices SET key_ver = ? WHERE dev_id = 1", (KEY_VER + 1,))
    srig.clock.advance(1_000)
    srig.status(1, FIX, counter=1, key_ver=KEY_VER + 1)
    assert srig.alerts("sos")[0]["cleared_at_ms"] == srig.clock()
    assert srig.tracker(1)["key_ver"] == KEY_VER + 1


IDS = json.loads(
    (Path(__file__).resolve().parents[3] / "protocol/test-vectors/ids.json").read_text()
)
RECENCY = next(c for c in IDS["cases"] if c["name"] == "urgent_recency_rule")


@pytest.mark.req("P6-R04")
@pytest.mark.decision("0011")
@pytest.mark.decision("0045")
def test_state_service_passes_the_urgent_recency_vector(srig: StateRig) -> None:
    """Every copy of `ids.json` `urgent_recency_rule`: a new event raises an alert, a retry
    does not, and every copy is answered with an acknowledgment request."""
    assert RECENCY["horizon_ms"] == EVENT_RETRY_HORIZON_MS
    counters: dict[tuple[int, int], int] = {}
    for copy in RECENCY["copies"]:
        dev, key_ver = copy["dev_id"], copy["key_ver"]
        with transaction(srig.ingest_db):  # the copy's key is the device's current key
            srig.ingest_db.execute(
                "UPDATE devices SET key_ver = ? WHERE dev_id = ?", (key_ver, dev)
            )
        counters[dev, key_ver] = counters.get((dev, key_ver), 0) + 1
        srig.clock.now = 1_794_787_200_000 + copy["received_at_ms"]
        alerts = len(srig.alerts())
        requests = len(srig.ack_requests)
        payload = srig.urgent(
            dev,
            MsgType[copy["event_type"]],
            copy["event_id"],
            FIX,
            counter=counters[dev, key_ver],
            key_ver=key_ver,
        )
        new = copy["expected"] == "new_event"
        assert len(srig.alerts()) == alerts + int(new), copy["note"]
        if new:
            latest = srig.alerts()[-1]
            assert (latest["dev_id"], latest["key_ver"], latest["event_id"]) == (
                dev,
                key_ver,
                copy["event_id"],
            ), copy["note"]
        assert copy["send_event_ack"] is True
        assert len(srig.ack_requests) == requests + 1, copy["note"]
        assert srig.ack_requests[-1].payload["msg_key"] == payload["msg_key"]
    active = srig.db.execute(
        "SELECT count(*) FROM alerts WHERE cleared_at_ms IS NULL GROUP BY dev_id, key_ver, "
        "event_id HAVING count(*) > 1"
    ).fetchall()
    assert active == [], "one active alert per logical event"
