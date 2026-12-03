"""Ingest's uplink receive path (plan Phase 5, milestones 2, 3, and 5)."""

import json
from typing import Any

import pytest

from fireteam_link.fake_tracker import Fix, tamper
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.protocol.constants import CommandAckResult, MsgType
from tests.ingest.conftest import (
    KEY_VER,
    VECTORS,
    Rig,
    assert_valid,
    keystore_json,
)

pytestmark = [pytest.mark.phase5]

PACKETS: dict[str, Any] = json.loads((VECTORS / "packets.json").read_text())
REPLAY: dict[str, Any] = json.loads((VECTORS / "replay.json").read_text())
UPLINK_TOPIC = {
    "STATUS": "status",
    "SOS": "urgent",
    "MAN_DOWN": "urgent",
    "COMMAND_ACK": "command-ack",
}
UPLINKS = [v for v in PACKETS["positive"] if v["direction"] == "UPLINK"]
PI_NEGATIVES = [v for v in PACKETS["negative"] if v["receiver"] == 0]
FIX = Fix(1_794_787_195, 405_000_123, -740_000_456, 140)


def _uplink_messages(rig: Rig) -> list[Any]:
    return rig.published("fl/v1/up/#")


@pytest.mark.req("P5-R08")
@pytest.mark.req("P5-R02")
@pytest.mark.req("P5-R05")
@pytest.mark.decision("0002")
@pytest.mark.decision("0014")
@pytest.mark.parametrize("vector", UPLINKS, ids=[v["name"] for v in UPLINKS])
def test_every_uplink_vector_is_published_once_and_valid(linked: Rig, vector: Any) -> None:
    packet = bytes.fromhex(vector["packet_hex"])
    header = vector["header"]
    linked.clock.advance(1234)
    linked.send(packet)

    messages = _uplink_messages(linked)
    assert len(messages) == 1
    m = messages[0]
    assert m.topic == f"fl/v1/up/{UPLINK_TOPIC[header['type']]}/{header['src']}"
    assert (m.qos, m.retain, m.expiry_s) == (1, False, None)
    assert_valid(m)
    p = m.payload
    assert p["msg_key"] == f"{header['src']}:{KEY_VER}:{header['counter']}"
    assert p["received_at_ms"] == linked.clock.now
    assert p["link"] == {
        "rssi_dbm_x10": linked.gateway.config.rssi_dbm_x10,
        "snr_db_x4": linked.gateway.config.snr_db_x4,
        "hop_count": header["hop_count"],
        "last_hop": header["last_hop"],
        "trusted": False,
    }
    for name, value in vector["body"].items():
        if name == "flags":
            continue
        if name == "result":
            value = CommandAckResult[value]
        assert p["body"][name] == value, name
    assert linked.count("packets", "msg_key = ?", p["msg_key"]) == 1
    assert linked.count("rejections") == 0


@pytest.mark.req("P5-R08")
@pytest.mark.req("P5-R02")
@pytest.mark.decision("0007")
@pytest.mark.decision("0009")
@pytest.mark.parametrize("vector", PI_NEGATIVES, ids=[v["name"] for v in PI_NEGATIVES])
def test_every_negative_vector_is_rejected_with_its_reason(linked: Rig, vector: Any) -> None:
    linked.send(bytes.fromhex(vector["packet_hex"]))

    expected = {vector["expected_reason"]}
    if vector["expected_net_id"] is None:
        # The vector is checked without a network filter; ingest always filters, so a changed
        # net_id fails step 1 before the tag is ever checked.
        expected.add("wrong_network")
    assert _uplink_messages(linked) == []
    rows = linked.db.execute("SELECT reason FROM rejections").fetchall()
    assert len(rows) == 1
    assert rows[0]["reason"] in expected
    assert linked.ingest.stats.rejected[rows[0]["reason"]] == 1
    assert linked.count("packets") == 0


@pytest.mark.req("P5-R02")
@pytest.mark.decision("0007")
def test_disabled_device_is_rejected_as_sender_or_direction(rig: Rig) -> None:
    rig.keystore = parse_keystore(keystore_json(enabled=(2,), disabled=(3,)))
    rig.ingest = rig.make_ingest()
    rig.connect_link()
    rig.send(rig.tracker(3).status(FIX))

    assert _uplink_messages(rig) == []
    assert rig.count("rejections", "reason = 'sender_or_direction' AND claimed_src = 3") == 1
    device = rig.db.execute("SELECT enabled FROM devices WHERE dev_id = 3").fetchone()
    assert device["enabled"] == 0


@pytest.mark.req("P5-R02")
def test_unknown_sender_and_wrong_key_publish_nothing(linked: Rig) -> None:
    linked.send(tamper.unknown_sender(9))
    linked.send(tamper.wrong_key(packet_for=2, sealed_with=3, counter=10))
    linked.send(tamper.flip(linked.tracker(2).status(FIX), 12))  # ciphertext
    linked.send(tamper.flip(linked.tracker(2).status(FIX), -1))  # tag

    reasons = [r["reason"] for r in linked.db.execute("SELECT reason FROM rejections")]
    assert reasons == ["sender_or_direction", "auth_failed", "auth_failed", "auth_failed"]
    assert _uplink_messages(linked) == []


@pytest.mark.req("P5-R02")
@pytest.mark.decision("0009")
def test_a_failed_tag_does_not_consume_the_counter(linked: Rig) -> None:
    tracker = linked.tracker(2)
    good = tracker.status(FIX)
    linked.send(tamper.flip(good, 12))
    linked.send(good)  # the genuine copy with the same counter is still new

    assert len(_uplink_messages(linked)) == 1


@pytest.mark.req("P5-R08")
@pytest.mark.req("P5-R03")
@pytest.mark.decision("0009")
@pytest.mark.parametrize("case", REPLAY["cases"], ids=[c["name"] for c in REPLAY["cases"]])
def test_replay_window_vectors_run_through_ingest(linked: Rig, case: Any) -> None:
    initial = case["initial"]
    if initial["highest"]:
        seen = int(initial["seen_hex"], 16)
        linked.db.execute(
            "INSERT INTO device_link_state (dev_id, key_ver, uplink_highest, uplink_bitmap, "
            "updated_at_ms) VALUES (2, ?, ?, ?, 0)",
            (KEY_VER, initial["highest"], seen - (1 << 64) if seen >= 1 << 63 else seen),
        )
    tracker = linked.tracker(2)
    sent: dict[int, bytes] = {}
    for step in case["steps"]:
        counter = step["counter"]
        if counter not in sent:
            tracker.counter = counter
            sent[counter] = tracker.status(FIX)
        before = len(_uplink_messages(linked))
        linked.send(sent[counter])
        published = len(_uplink_messages(linked)) - before
        if step["expected"] == "new":
            assert published == 1, step
        else:
            assert published == 0, step
            last = linked.db.execute(
                "SELECT reason, counter FROM rejections ORDER BY rejection_id DESC LIMIT 1"
            ).fetchone()
            assert (last["reason"], last["counter"]) == (step["expected"], counter)

    row = linked.db.execute(
        "SELECT uplink_highest, uplink_bitmap FROM device_link_state WHERE dev_id = 2"
    ).fetchone()
    assert row["uplink_highest"] == case["final"]["highest"]
    assert row["uplink_bitmap"] % (1 << 64) == int(case["final"]["seen_hex"], 16)


@pytest.mark.req("P5-R03")
@pytest.mark.decision("0009")
def test_replays_before_and_after_a_restart_publish_nothing(linked: Rig) -> None:
    t2, t3 = linked.tracker(2), linked.tracker(3)
    captured = [
        t2.status(FIX),
        t3.sos(),
        t2.status(FIX, moving=True),
        t3.command_ack(4, CommandAckResult.ACCEPTED),
    ]
    for packet in captured:
        linked.send(packet)
    assert len(_uplink_messages(linked)) == 4

    for packet in captured:
        linked.send(packet)
    assert len(_uplink_messages(linked)) == 4

    linked.restart()
    linked.connect_link()
    for packet in captured:
        linked.send(packet)
    assert len(_uplink_messages(linked)) == 4
    assert linked.count("rejections", "reason = 'duplicate'") == 8
    linked.send(t2.status(FIX))  # fresh traffic still flows
    assert len(_uplink_messages(linked)) == 5


@pytest.mark.req("P5-R02")
@pytest.mark.decision("0009")
def test_body_invalid_marks_the_counter_but_publishes_nothing(linked: Rig) -> None:
    vector = next(v for v in PI_NEGATIVES if v["name"] == "status_fix_flag_without_time")
    packet = bytes.fromhex(vector["packet_hex"])
    linked.send(packet)
    linked.send(packet)

    reasons = [r["reason"] for r in linked.db.execute("SELECT reason FROM rejections")]
    assert reasons == ["body_invalid", "duplicate"]
    assert linked.count("packets") == 0


@pytest.mark.req("P5-R05")
@pytest.mark.decision("0010")
def test_relayed_copy_carries_untrusted_hop_fields(linked: Rig) -> None:
    linked.tracker(2, via_relay=3)
    linked.send(linked.gateway.trackers[2].sos())

    (m,) = _uplink_messages(linked)
    assert m.topic == "fl/v1/up/urgent/2"
    assert m.payload["link"]["hop_count"] == 1
    assert m.payload["link"]["last_hop"] == 3
    assert m.payload["link"]["trusted"] is False
    row = linked.db.execute("SELECT hop_count, last_hop FROM packets").fetchone()
    assert (row["hop_count"], row["last_hop"]) == (1, 3)


@pytest.mark.req("P5-R05")
def test_urgent_copies_are_each_published_with_their_own_msg_key(linked: Rig) -> None:
    tracker = linked.tracker(2)
    linked.send(tracker.sos())
    for _ in range(4):
        linked.send(tracker.urgent_attempt(MsgType.SOS))

    messages = linked.published("fl/v1/up/urgent/2")
    assert [m.payload["body"]["attempt"] for m in messages] == [1, 2, 3, 4, 5]
    assert len({m.payload["msg_key"] for m in messages}) == 5
    assert {m.payload["body"]["event_id"] for m in messages} == {1}


@pytest.mark.req("P5-R05")
def test_clock_skew_is_the_median_of_receive_minus_fix_time(linked: Rig) -> None:
    tracker = linked.tracker(2)
    assert linked.ingest.clock_skew_s() is None
    for lag_s in (1, 2, 30):
        fix_time = linked.clock.now // 1000 - lag_s
        linked.send(tracker.status(Fix(fix_time, 0, 0)))
    linked.send(tracker.status(None))  # no fix: not a sample
    assert linked.ingest.clock_skew_s() == pytest.approx(2.0)
