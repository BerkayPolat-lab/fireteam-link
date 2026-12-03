"""Ingest's downlink path (plan Phase 5, milestones 4 and 6)."""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import MemoryBus
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK
from fireteam_link.ingest.core import TX_RESULT_TIMEOUT_MS
from fireteam_link.protocol.constants import MsgType, TxStatus
from fireteam_link.protocol.ids import UrgentEventRegistry, UrgentVerdict
from tests.ingest.conftest import (
    KEY_VER,
    VECTORS,
    Rig,
    assert_valid,
    seed_delivery,
    seed_urgent_event,
)

pytestmark = [pytest.mark.phase5]

PACKETS: dict[str, Any] = json.loads((VECTORS / "packets.json").read_text())
DOWN = {v["name"]: v for v in PACKETS["positive"] if v["direction"] == "DOWNLINK"}


def _state(rig: Rig) -> MemoryBus:
    return rig.broker.client("state")


def _outbox(rig: Rig) -> MemoryBus:
    return rig.broker.client("outbox")


def event_ack_request(dev_id: int, event_id: int, event_type: str, counter: int = 1) -> Any:
    return {
        "schema": "fl.down.event-ack/1",
        "request_id": f"e-{dev_id}-{KEY_VER}-{event_id}-{counter}",
        "msg_key": f"{dev_id}:{KEY_VER}:{counter}",
        "dev_id": dev_id,
        "key_ver": KEY_VER,
        "event_id": event_id,
        "event_type": event_type,
    }


def command_request(
    delivery_id: int, dev_id: int, cmd_id: int, text: str, attempt: int = 1, key_ver: int = KEY_VER
) -> Any:
    return {
        "schema": "fl.down.command/1",
        "request_id": f"d-{delivery_id}-a{attempt}",
        "delivery_id": delivery_id,
        "attempt": attempt,
        "dev_id": dev_id,
        "key_ver": key_ver,
        "cmd_id": cmd_id,
        "text": text,
    }


def _set_downlink_next(rig: Rig, dev_id: int, counter: int) -> None:
    rig.db.execute(
        "INSERT INTO device_link_state (dev_id, key_ver, downlink_next, updated_at_ms) "
        "VALUES (?, ?, ?, 0)",
        (dev_id, KEY_VER, counter),
    )


def _results(rig: Rig) -> list[Any]:
    messages = rig.published("fl/v1/down/result/+")
    for m in messages:
        assert_valid(m)
        assert (m.qos, m.retain) == (1, False)
    return [m.payload for m in messages]


# Encoding --------------------------------------------------------------------------------


@pytest.mark.req("P5-R08")
@pytest.mark.req("P5-R06")
@pytest.mark.decision("0008")
@pytest.mark.parametrize("name", ["event_ack_sos", "event_ack_man_down_min", "event_ack_max"])
def test_event_ack_matches_the_vector_byte_for_byte(linked: Rig, db_path: Path, name: str) -> None:
    vector = DOWN[name]
    dst, counter = vector["header"]["dst"], vector["header"]["counter"]
    body = vector["body"]
    seed_urgent_event(db_path, dst, body["event_id"], body["event_type"])
    _set_downlink_next(linked, dst, counter)

    _state(linked).publish(
        DOWN_EVENT_ACK, event_ack_request(dst, body["event_id"], body["event_type"]), dev=dst
    )
    linked.pump()

    (tx,) = linked.gateway.received_tx
    assert tx.packet.hex() == vector["packet_hex"]
    assert _results(linked) == []  # EVENT_ACK outcomes are logged, never published


@pytest.mark.req("P5-R08")
@pytest.mark.req("P5-R06")
@pytest.mark.decision("0008")
@pytest.mark.parametrize("name", ["command_typical", "command_max_48_chars"])
def test_command_matches_the_vector_byte_for_byte(linked: Rig, db_path: Path, name: str) -> None:
    vector = DOWN[name]
    dst, counter = vector["header"]["dst"], vector["header"]["counter"]
    body = vector["body"]
    seed_delivery(db_path, 42, dst, body["cmd_id"], body["text"])
    _set_downlink_next(linked, dst, counter)

    request = command_request(42, dst, body["cmd_id"], body["text"], attempt=body["attempt"])
    _outbox(linked).publish(DOWN_COMMAND, request, dev=dst)
    linked.pump()

    (tx,) = linked.gateway.received_tx
    assert tx.packet.hex() == vector["packet_hex"]
    (result,) = _results(linked)
    assert result["outcome"] == "sent"
    assert result["counter"] == counter
    assert result["tx_status"] == TxStatus.OK
    assert result["request_id"] == request["request_id"]


# Authorization ---------------------------------------------------------------------------


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0014")
def test_event_ack_without_a_recorded_event_is_refused(linked: Rig, db_path: Path) -> None:
    seed_urgent_event(db_path, 2, 17, "SOS")
    state = _state(linked)
    state.publish(DOWN_EVENT_ACK, event_ack_request(2, 18, "SOS"), dev=2)  # unknown ID
    state.publish(DOWN_EVENT_ACK, event_ack_request(2, 17, "MAN_DOWN"), dev=2)  # wrong type
    bad_ver = {**event_ack_request(2, 17, "SOS"), "key_ver": KEY_VER + 1}
    state.publish(DOWN_EVENT_ACK, bad_ver, dev=2)  # not the provisioned key_ver
    state.publish(DOWN_EVENT_ACK, event_ack_request(2, 17, "SOS"), dev=3)  # topic mismatch
    linked.pump()

    assert linked.gateway.received_tx == []
    assert linked.ingest.stats.downlinks_refused["event_ack"] == 4
    assert linked.count("device_link_state", "downlink_next > 1") == 0


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0014")
@pytest.mark.parametrize(
    ("status", "request_change"),
    [
        ("acknowledged", {}),
        ("unconfirmed", {}),
        ("pending", {"text": "Different text"}),
        ("pending", {"cmd_id": 10}),
        ("pending", {"delivery_id": 43}),
        ("pending", {"key_ver": KEY_VER + 1}),
    ],
)
def test_command_without_a_live_delivery_is_refused(
    linked: Rig, db_path: Path, status: str, request_change: dict[str, Any]
) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold at checkpoint B", status=status)
    request = {**command_request(42, 2, 9, "Hold at checkpoint B"), **request_change}
    _outbox(linked).publish(DOWN_COMMAND, request, dev=2)
    linked.pump()

    assert linked.gateway.received_tx == []
    (result,) = _results(linked)
    assert result["outcome"] == "refused"
    assert (result["counter"], result["tx_status"], result["airtime_ms"]) == (None, None, None)


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0014")
def test_only_state_and_outbox_may_request_downlinks(linked: Rig) -> None:
    api = linked.broker.client("api")
    with pytest.raises(PermissionError):
        api.publish(DOWN_COMMAND, command_request(1, 2, 1, "x"), dev=2)
    with pytest.raises(PermissionError):
        _outbox(linked).publish(DOWN_EVENT_ACK, event_ack_request(2, 1, "SOS"), dev=2)
    with pytest.raises(PermissionError):
        _state(linked).publish(DOWN_COMMAND, command_request(1, 2, 1, "x"), dev=2)


# Counters --------------------------------------------------------------------------------


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0008")
def test_downlink_counter_is_committed_before_send_and_survives_restart(
    linked: Rig, db_path: Path
) -> None:
    seed_urgent_event(db_path, 2, 17, "SOS")
    for _ in range(3):
        _state(linked).publish(DOWN_EVENT_ACK, event_ack_request(2, 17, "SOS"), dev=2)
        linked.pump()
    linked.restart()
    linked.connect_link()
    _state(linked).publish(DOWN_EVENT_ACK, event_ack_request(2, 17, "SOS"), dev=2)
    linked.pump()

    counters = [int.from_bytes(tx.packet[4:8], "little") for tx in linked.gateway.received_tx]
    assert counters == [1, 2, 3, 4]
    row = linked.db.execute(
        "SELECT downlink_next, downlink_highest FROM device_link_state"
    ).fetchone()
    assert (row["downlink_next"], row["downlink_highest"]) == (5, 4)


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0008")
def test_exhausted_downlink_counter_sends_nothing(linked: Rig, db_path: Path) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold")
    _set_downlink_next(linked, 2, 0xFFFFFFFF + 1)
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold"), dev=2)
    linked.pump()

    assert linked.gateway.received_tx == []
    (result,) = _results(linked)
    assert result["outcome"] == "failed"


# Re-acknowledging urgent retries -----------------------------------------------------------


@pytest.mark.req("P5-R04")
@pytest.mark.decision("0011")
def test_five_copies_of_one_sos_get_five_acks_and_one_event(linked: Rig, db_path: Path) -> None:
    """Ingest publishes every copy; a state double applies the recency rule (decision 0011),
    records the event once, and requests an EVENT_ACK for every copy, which ingest sends."""
    registry = UrgentEventRegistry()
    state = _state(linked)
    recorded: list[int] = []

    def on_urgent(message: Any) -> None:
        p = message.payload
        verdict = registry.record(
            p["dev_id"],
            p["key_ver"],
            p["body"]["event_id"],
            MsgType[p["type"]],
            p["received_at_ms"],
        )
        if verdict is UrgentVerdict.NEW_EVENT:
            seed_urgent_event(db_path, p["dev_id"], p["body"]["event_id"], p["type"])
            recorded.append(p["body"]["event_id"])
        request = event_ack_request(p["dev_id"], p["body"]["event_id"], p["type"], p["counter"])
        state.publish(DOWN_EVENT_ACK, request, dev=p["dev_id"])

    from fireteam_link.bus.topics import UP_URGENT

    state.subscribe(UP_URGENT, on_urgent)
    linked.gateway.config.downlink_loss = 1.0  # every acknowledgment is lost on air
    tracker = linked.tracker(2)
    linked.send(tracker.sos())
    for _ in range(4):
        linked.clock.advance(4000)
        linked.send(tracker.urgent_attempt(MsgType.SOS))

    assert recorded == [1]
    acks = [tx for tx in linked.gateway.received_tx if tx.packet[0] & 0x1F == MsgType.EVENT_ACK]
    assert len(acks) == 5
    assert len({tx.packet[4:8] for tx in acks}) == 5  # a new downlink counter each time
    assert not tracker.acked(MsgType.SOS)

    linked.gateway.config.downlink_loss = 0.0
    linked.send(tracker.urgent_attempt(MsgType.SOS))
    assert tracker.acked(MsgType.SOS)
    assert recorded == [1]


# TX_RESULT handling ------------------------------------------------------------------------


@pytest.mark.req("P5-R06")
def test_failed_transmission_publishes_failed_with_the_counter(linked: Rig, db_path: Path) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold")
    linked.gateway.config.tx_status = TxStatus.CHANNEL_BUSY
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold"), dev=2)
    linked.pump()

    (result,) = _results(linked)
    assert (result["outcome"], result["counter"], result["tx_status"]) == ("failed", 1, 1)


@pytest.mark.req("P5-R06")
def test_missing_tx_result_times_out_as_failed(linked: Rig, db_path: Path) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold")
    linked.gateway.config.answer_tx = False
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold"), dev=2)
    linked.pump()
    linked.clock.advance(TX_RESULT_TIMEOUT_MS - 1)
    linked.ingest.expire_inflight()
    assert _results(linked) == []
    linked.clock.advance(1)
    linked.ingest.expire_inflight()

    (result,) = _results(linked)
    assert (result["outcome"], result["counter"], result["tx_status"]) == ("failed", 1, None)


@pytest.mark.req("P5-R01")
@pytest.mark.req("P5-R06")
def test_serial_disconnect_fails_pending_attempts(linked: Rig, db_path: Path) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold")
    linked.gateway.config.answer_tx = False
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold"), dev=2)
    linked.pump()
    linked.ingest.link_down()

    (result,) = _results(linked)
    assert result["outcome"] == "failed"
    assert result["tx_status"] is None

    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold", attempt=2), dev=2)
    assert _results(linked)[-1]["outcome"] == "failed"  # no gateway: nothing is sent
    assert len(linked.gateway.received_tx) == 1


@pytest.mark.req("P5-R01")
def test_gateway_restart_resends_pending_downlinks(linked: Rig, db_path: Path) -> None:
    seed_delivery(db_path, 42, 2, 9, "Hold")
    linked.gateway.config.answer_tx = False
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold"), dev=2)
    linked.pump()
    linked.gateway.config.answer_tx = True
    linked.ingest.feed(linked.gateway.restart(boot_id=0x0BADBEEF))
    linked.pump()

    first, second = linked.gateway.received_tx
    assert first.packet == second.packet  # same counter and nonce: never a nonce reuse
    (result,) = _results(linked)
    assert result["outcome"] == "sent"
    assert linked.ingest.stats.gateway_restarts == 1


@pytest.mark.req("P5-R06")
def test_command_reaches_the_tracker_and_its_ack_is_published(linked: Rig, db_path: Path) -> None:
    tracker = linked.tracker(2, via_relay=3)
    seed_delivery(db_path, 42, 2, 9, "Hold at checkpoint B")
    _outbox(linked).publish(DOWN_COMMAND, command_request(42, 2, 9, "Hold at checkpoint B"), dev=2)
    linked.pump()
    _outbox(linked).publish(
        DOWN_COMMAND, command_request(42, 2, 9, "Hold at checkpoint B", attempt=2), dev=2
    )
    linked.pump()

    assert tracker.messages == ["Hold at checkpoint B"]  # shown once
    acks = linked.published("fl/v1/up/command-ack/2")
    assert [m.payload["body"] for m in acks] == [
        {"cmd_id": 9, "result": 0},
        {"cmd_id": 9, "result": 1},
    ]
    for m in acks:
        assert_valid(m)
        assert m.payload["link"]["last_hop"] == 3
