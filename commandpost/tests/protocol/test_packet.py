"""Packet layout (plan.md Phase 1, Radio and firmware, milestone 1)."""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import (
    MAX_PACKET_LEN,
    CommandAckResult,
    MsgType,
    StatusFlag,
)
from fireteam_link.protocol.packet import (
    REJECT_REASONS,
    Body,
    CommandAckBody,
    CommandBody,
    EventAckBody,
    Header,
    StatusBody,
    UrgentBody,
    decode_packet,
    encode_packet,
)
from fireteam_link.protocol.vectors import check_negative

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R01"),
    pytest.mark.decision("0001"),
    pytest.mark.decision("0002"),
]

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "protocol/test-vectors/packets.json").read_text()
)
POSITIVE: list[dict[str, Any]] = VECTORS["positive"]
NEGATIVE: list[dict[str, Any]] = VECTORS["negative"]
LORA_MAX_PAYLOAD = 255  # SX1262 FIFO limit for one packet


def _flags(names: list[str]) -> StatusFlag:
    flags = StatusFlag(0)
    for name in names:
        flags |= StatusFlag[name]
    return flags


def _from_json(v: dict[str, Any]) -> tuple[Header, Body]:
    h = v["header"]
    header = Header(
        MsgType[h["type"]],
        h["net_id"],
        h["src"],
        h["dst"],
        h["counter"],
        h["hop_count"],
        h["hop_limit"],
        h["last_hop"],
        h["version"],
    )
    b = v["body"]
    body: Body
    match header.type:
        case MsgType.STATUS:
            body = StatusBody(
                b["fix_time"],
                b["lat_e7"],
                b["lon_e7"],
                b["speed_cms"],
                b["hdop_x10"],
                b["sats"],
                b["battery_mv"],
                _flags(b["flags"]),
            )
        case MsgType.SOS | MsgType.MAN_DOWN:
            body = UrgentBody(
                b["event_id"],
                b["attempt"],
                b["fix_time"],
                b["lat_e7"],
                b["lon_e7"],
                _flags(b["flags"]),
            )
        case MsgType.EVENT_ACK:
            body = EventAckBody(b["event_id"], MsgType[b["event_type"]])
        case MsgType.COMMAND:
            body = CommandBody(b["cmd_id"], b["attempt"], b["text"].encode("ascii"))
        case MsgType.COMMAND_ACK:
            body = CommandAckBody(b["cmd_id"], CommandAckResult[b["result"]])
    return header, body


@pytest.mark.parametrize("v", POSITIVE, ids=lambda v: v["name"])
def test_encode_matches_vector(v: dict[str, Any]) -> None:
    header, body = _from_json(v)
    packet = encode_packet(header, body, bytes.fromhex(v["key_hex"]))
    assert packet.hex() == v["packet_hex"]
    assert body.encode().hex() == v["plaintext_hex"]


@pytest.mark.parametrize("v", POSITIVE, ids=lambda v: v["name"])
def test_decode_round_trips(v: dict[str, Any]) -> None:
    header, body = _from_json(v)
    decoded = decode_packet(bytes.fromhex(v["packet_hex"]), bytes.fromhex(v["key_hex"]), 1)
    assert decoded.header == header
    assert decoded.body == body


def test_every_type_has_min_max_and_typical_vectors() -> None:
    for msg_type in MsgType:
        names = [v["name"] for v in POSITIVE if v["header"]["type"] == msg_type.name]
        assert len(names) >= 3, msg_type
        assert any("min" in n for n in names), msg_type
        assert any("max" in n for n in names), msg_type


@pytest.mark.parametrize("v", POSITIVE, ids=lambda v: v["name"])
def test_packet_fits_lora_payload_limit(v: dict[str, Any]) -> None:
    assert v["packet_len"] == len(bytes.fromhex(v["packet_hex"]))
    assert v["packet_len"] <= MAX_PACKET_LEN <= LORA_MAX_PAYLOAD


def test_sizes_per_type() -> None:
    expected = {"STATUS": 45, "SOS": 42, "MAN_DOWN": 42, "EVENT_ACK": 29, "COMMAND_ACK": 29}
    for v in POSITIVE:
        name = v["header"]["type"]
        if name == "COMMAND":
            assert v["packet_len"] == 30 + v["body"]["text_len"]
        else:
            assert v["packet_len"] == expected[name]


@pytest.mark.parametrize("v", NEGATIVE, ids=lambda v: v["name"])
def test_negative_vector_rejected_with_named_reason(v: dict[str, Any]) -> None:
    assert v["expected_reason"] in REJECT_REASONS
    assert check_negative(v) == v["expected_reason"]


def test_negative_vectors_cover_plan_cases() -> None:
    reasons = {v["expected_reason"] for v in NEGATIVE}
    assert {"truncated", "unknown_type", "unsupported_version", "trailing_bytes"} <= reasons
    assert {"auth_failed", "sender_or_direction", "body_invalid"} <= reasons


def test_command_text_must_be_printable_ascii() -> None:
    with pytest.raises(ValueError, match="printable ASCII"):
        CommandBody(1, 1, "Hold at checkpoint \u2013 B".encode()).encode()
    with pytest.raises(ValueError, match="48"):
        CommandBody(1, 1, b"x" * 49).encode()


def test_tracker_shows_question_mark_for_bytes_outside_range() -> None:
    assert CommandBody(1, 1, b"A\x7fB\x1fC\xe2").display_text() == "A?B?C?"


def test_broadcast_is_never_encrypted_traffic() -> None:
    v = next(n for n in NEGATIVE if n["name"] == "uplink_broadcast")
    assert check_negative(v) == "sender_or_direction"
