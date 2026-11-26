"""Generates the shared test vectors in `protocol/test-vectors/` from the reference code.

The vectors are the executable contract between the firmware (C, from Phase 3) and the Pi
(Python, from Phase 4): both load the same files and must produce the same bytes and verdicts.
Every value is produced here, never written by hand, and generation is deterministic, so CI can
check that the committed files match the reference exactly:

    uv run python -m fireteam_link.protocol.vectors            # rewrite the files
    uv run python -m fireteam_link.protocol.vectors --check    # exit 1 if any file would change

The keys below are test-only keys derived from a public label. They protect nothing.
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fireteam_link.protocol.constants import (
    COMMAND_ID_WINDOW,
    EVENT_RETRY_HORIZON_MS,
    REPLAY_WINDOW,
    SEEN_CACHE_ENTRIES,
    SEEN_CACHE_TTL_MS,
    CommandAckResult,
    Direction,
    FrameType,
    MsgType,
    StatusFlag,
    TxStatus,
)
from fireteam_link.protocol.counters import EventIds, FakeNvs
from fireteam_link.protocol.crypto import build_nonce, seal
from fireteam_link.protocol.framing import (
    FrameDecoder,
    Heartbeat,
    Hello,
    RadioRx,
    RadioTx,
    TxResult,
    encode_frame,
)
from fireteam_link.protocol.ids import (
    CommandIdAllocator,
    TrackerCommandWindow,
    UrgentEventRegistry,
)
from fireteam_link.protocol.ordering import Sample, TrackerModel
from fireteam_link.protocol.packet import (
    Body,
    CommandAckBody,
    CommandBody,
    EventAckBody,
    Header,
    Malformed,
    StatusBody,
    UrgentBody,
    encode_packet,
    receive_uplink,
)
from fireteam_link.protocol.relay import Relay, relayed_copy
from fireteam_link.protocol.replay import ReplayWindow

Json = dict[str, Any]

NET_ID = 1
GENERATOR = "commandpost: uv run python -m fireteam_link.protocol.vectors"
DEFAULT_OUT = Path(__file__).resolve().parents[4] / "protocol" / "test-vectors"


def test_key(dev_id: int) -> bytes:
    """Test-only key for a device: the first 16 bytes of SHA-256 of a public label."""
    return hashlib.sha256(f"fireteam-link test-only key for device {dev_id}".encode()).digest()[:16]


# Packets -----------------------------------------------------------------------------------


def _flags(names: list[str]) -> StatusFlag:
    flags = StatusFlag(0)
    for name in names:
        flags |= StatusFlag[name]
    return flags


def _flag_names(flags: int) -> list[str]:
    return [f.name for f in StatusFlag if flags & f and f.name is not None]


def _header_json(h: Header) -> Json:
    return {
        "version": h.version,
        "type": h.type.name,
        "net_id": h.net_id,
        "src": h.src,
        "dst": h.dst,
        "counter": h.counter,
        "hop_count": h.hop_count,
        "hop_limit": h.hop_limit,
        "last_hop": h.last_hop,
    }


def _body_json(body: Body) -> Json:
    match body:
        case StatusBody():
            return {
                "fix_time": body.fix_time,
                "lat_e7": body.lat_e7,
                "lon_e7": body.lon_e7,
                "speed_cms": body.speed_cms,
                "hdop_x10": body.hdop_x10,
                "sats": body.sats,
                "battery_mv": body.battery_mv,
                "flags": _flag_names(body.flags),
            }
        case UrgentBody():
            return {
                "event_id": body.event_id,
                "attempt": body.attempt,
                "fix_time": body.fix_time,
                "lat_e7": body.lat_e7,
                "lon_e7": body.lon_e7,
                "flags": _flag_names(body.flags),
            }
        case EventAckBody():
            return {"event_id": body.event_id, "event_type": body.event_type.name}
        case CommandBody():
            return {
                "cmd_id": body.cmd_id,
                "attempt": body.attempt,
                "text_len": len(body.text),
                "text": body.text.decode("ascii"),
            }
        case CommandAckBody():
            return {"cmd_id": body.cmd_id, "result": body.result.name}


def _tracker_of(h: Header) -> int:
    return h.src if h.src != 0 else h.dst


def _packet_vector(name: str, note: str, h: Header, body: Body) -> Json:
    key = test_key(_tracker_of(h))
    packet = encode_packet(h, body, key)
    return {
        "name": name,
        "note": note,
        "key_hex": key.hex(),
        "direction": h.direction.name,
        "nonce_hex": build_nonce(h.direction, h.net_id, h.src, h.dst, h.counter).hex(),
        "header": _header_json(h),
        "body": _body_json(body),
        "plaintext_hex": body.encode().hex(),
        "packet_len": len(packet),
        "packet_hex": packet.hex(),
    }


def _up(
    t: MsgType, src: int, counter: int, hop_count: int = 0, last_hop: int | None = None
) -> Header:
    return Header(t, NET_ID, src, 0, counter, hop_count, 2, src if last_hop is None else last_hop)


def _down(t: MsgType, dst: int, counter: int) -> Header:
    return Header(t, NET_ID, 0, dst, counter, 0, 2, 0)


URGENT_SOS_FIRST = UrgentBody(
    17, 1, 1794787195, 405000123, -740000456, _flags(["FIX_VALID", "SOS_ACTIVE"])
)
URGENT_SOS_RETRY = UrgentBody(
    17, 2, 1794787195, 405000123, -740000456, _flags(["FIX_VALID", "SOS_ACTIVE"])
)

PRINTABLE_48 = bytes(range(0x20, 0x7F))[:24] + bytes(range(0x7E, 0x20, -1))[:24]

TYPICAL_STATUS = StatusBody(
    1794787200,
    405000000,
    -740000000,
    140,
    9,
    11,
    4012,
    _flags(["FIX_VALID", "MOVING", "RELAY_ENABLED"]),
)


def positive_packets() -> list[Json]:
    s = MsgType.STATUS
    v = [
        _packet_vector(
            "status_moving_valid_fix",
            "Typical moving status with a valid fix (the example in the radio plan).",
            _up(s, 2, 4096),
            TYPICAL_STATUS,
        ),
        _packet_vector(
            "status_min_no_fix",
            "Minimum field values: no fix, nothing set, battery unavailable, counter 1.",
            _up(s, 1, 1),
            StatusBody(0, 0, 0, 0, 0, 0, 0, StatusFlag(0)),
        ),
        _packet_vector(
            "status_max_fields",
            "Maximum field values and every flag set, counter at its last value.",
            _up(s, 0xFD, 0xFFFFFFFF),
            StatusBody(
                0xFFFFFFFF, 900000000, 1800000000, 0xFFFF, 0xFF, 0xFF, 0xFFFF, StatusFlag(0xFF)
            ),
        ),
        _packet_vector(
            "status_negative_coordinates_low_battery",
            "Southern and western coordinates at their limits, low battery, still.",
            _up(s, 3, 70000),
            StatusBody(
                1794790000,
                -900000000,
                -1800000000,
                0,
                15,
                6,
                3350,
                _flags(["FIX_VALID", "LOW_BATTERY"]),
            ),
        ),
        _packet_vector(
            "status_imu_fault_unknown_hdop",
            "IMU fault reported and HDOP unknown (0xFF).",
            _up(s, 2, 4097),
            StatusBody(
                1794787210,
                405000100,
                -740000100,
                0,
                0xFF,
                4,
                3900,
                _flags(["FIX_VALID", "IMU_FAULT"]),
            ),
        ),
        _packet_vector(
            "status_relayed_once",
            "The typical status as relayed by tracker 3: hop_count 1, last_hop 3.",
            _up(s, 2, 4096, hop_count=1, last_hop=3),
            TYPICAL_STATUS,
        ),
        _packet_vector(
            "sos_typical",
            "First SOS attempt carrying the last valid fix.",
            _up(MsgType.SOS, 2, 4126),
            URGENT_SOS_FIRST,
        ),
        _packet_vector(
            "sos_relayed_retry",
            "Second attempt of the same SOS event with a new counter, as relayed by tracker 3;"
            " the packet behind the plan's fl/v1/up/urgent example.",
            _up(MsgType.SOS, 2, 4127, hop_count=1, last_hop=3),
            URGENT_SOS_RETRY,
        ),
        _packet_vector(
            "sos_min_never_fixed",
            "Minimum values: event 1, attempt 1, never fixed.",
            _up(MsgType.SOS, 1, 1),
            UrgentBody(1, 1, 0, 0, 0, _flags(["SOS_ACTIVE"])),
        ),
        _packet_vector(
            "sos_max_retry_older_fix",
            "Maximum values: event 65535, attempt 255, an older fix while the current fix is lost.",
            _up(MsgType.SOS, 0xFD, 0xFFFFFFFE),
            UrgentBody(0xFFFF, 0xFF, 1794780000, 900000000, 1800000000, _flags(["SOS_ACTIVE"])),
        ),
        _packet_vector(
            "man_down_typical",
            "Man-down alarm after the countdown expired.",
            _up(MsgType.MAN_DOWN, 3, 9000),
            UrgentBody(
                5, 1, 1794787300, 405001000, -740002000, _flags(["FIX_VALID", "MAN_DOWN_ACTIVE"])
            ),
        ),
        _packet_vector(
            "man_down_min",
            "Minimum values.",
            _up(MsgType.MAN_DOWN, 1, 2),
            UrgentBody(1, 1, 0, 0, 0, _flags(["MAN_DOWN_ACTIVE"])),
        ),
        _packet_vector(
            "man_down_max",
            "Maximum values.",
            _up(MsgType.MAN_DOWN, 0xFD, 0xFFFFFFFF),
            UrgentBody(0xFFFF, 0xFF, 0xFFFFFFFF, -900000000, -1800000000, StatusFlag(0xFF)),
        ),
        _packet_vector(
            "event_ack_sos",
            "Acknowledgment of SOS event 17.",
            _down(MsgType.EVENT_ACK, 2, 812),
            EventAckBody(17, MsgType.SOS),
        ),
        _packet_vector(
            "event_ack_sos_relayed",
            "event_ack_sos as relayed by tracker 3 to tracker 2: hop_count 1, last_hop 3.",
            Header(MsgType.EVENT_ACK, NET_ID, 0, 2, 812, 1, 2, 3),
            EventAckBody(17, MsgType.SOS),
        ),
        _packet_vector(
            "event_ack_man_down_min",
            "Acknowledgment of man-down event 1 with downlink counter 1.",
            _down(MsgType.EVENT_ACK, 1, 1),
            EventAckBody(1, MsgType.MAN_DOWN),
        ),
        _packet_vector(
            "event_ack_max",
            "Highest event ID and downlink counter.",
            _down(MsgType.EVENT_ACK, 0xFD, 0xFFFFFFFF),
            EventAckBody(0xFFFF, MsgType.SOS),
        ),
        _packet_vector(
            "command_typical",
            "Third attempt of a typical operator message.",
            _down(MsgType.COMMAND, 2, 813),
            CommandBody(9, 3, b"Hold at checkpoint B"),
        ),
        _packet_vector(
            "command_min_empty_text",
            "Smallest COMMAND on the wire (30 bytes); the API never sends empty text.",
            _down(MsgType.COMMAND, 1, 1),
            CommandBody(1, 1, b""),
        ),
        _packet_vector(
            "command_max_48_chars",
            "48 printable ASCII characters, including both ends of the range: the 78-byte maximum.",
            _down(MsgType.COMMAND, 0xFD, 0xFFFFFFFF),
            CommandBody(0xFFFF, 8, PRINTABLE_48),
        ),
        _packet_vector(
            "command_ack_min",
            "Command 1 accepted, uplink counter 1.",
            _up(MsgType.COMMAND_ACK, 1, 1),
            CommandAckBody(1, CommandAckResult.ACCEPTED),
        ),
        _packet_vector(
            "command_ack_typical_accepted",
            "Command 9 accepted and shown now.",
            _up(MsgType.COMMAND_ACK, 2, 4130),
            CommandAckBody(9, CommandAckResult.ACCEPTED),
        ),
        _packet_vector(
            "command_ack_duplicate",
            "A repeat of command 9, acknowledged again without showing it.",
            _up(MsgType.COMMAND_ACK, 2, 4131),
            CommandAckBody(9, CommandAckResult.DUPLICATE),
        ),
        _packet_vector(
            "command_ack_max",
            "Highest command ID.",
            _up(MsgType.COMMAND_ACK, 0xFD, 0xFFFFFFFF),
            CommandAckBody(0xFFFF, CommandAckResult.ACCEPTED),
        ),
    ]
    return v


def _flip(packet: bytes, index: int, mask: int = 0x01) -> bytes:
    b = bytearray(packet)
    b[index] ^= mask
    return bytes(b)


def _set_byte(packet: bytes, index: int, value: int) -> bytes:
    b = bytearray(packet)
    b[index] = value
    return bytes(b)


def _reseal(h: Header, plaintext: bytes, direction: Direction | None = None) -> bytes:
    """Seals arbitrary plaintext, for vectors that must pass the tag and fail validation."""
    return seal(test_key(_tracker_of(h)), direction or h.direction, h.encode(), plaintext)


def negative_packets() -> list[Json]:
    status = encode_packet(_up(MsgType.STATUS, 2, 4096), TYPICAL_STATUS, test_key(2))
    command = encode_packet(
        _down(MsgType.COMMAND, 2, 813), CommandBody(9, 3, b"Hold at checkpoint B"), test_key(2)
    )
    cases: list[tuple[str, str, bytes, int, str]] = [
        # name, note, packet, receiving tracker (0 = the Pi), expected reason
        ("too_short", "Shorter than the header and tag.", status[:25], 0, "truncated"),
        ("status_truncated_body", "STATUS missing its last byte.", status[:-1], 0, "truncated"),
        (
            "status_trailing_byte",
            "STATUS with one extra byte.",
            status + b"\x00",
            0,
            "trailing_bytes",
        ),
        (
            "command_trailing_bytes",
            "COMMAND longer than the 78-byte maximum.",
            command + bytes(60),
            2,
            "trailing_bytes",
        ),
        (
            "unknown_type_0x07",
            "Type 7 is not defined.",
            _set_byte(status, 0, 0x27),
            0,
            "unknown_type",
        ),
        (
            "unknown_type_0x00",
            "Type 0 is not defined.",
            _set_byte(status, 0, 0x20),
            0,
            "unknown_type",
        ),
        (
            "unsupported_version_2",
            "Protocol version 2.",
            _set_byte(status, 0, 0x41),
            0,
            "unsupported_version",
        ),
        (
            "unsupported_version_0",
            "Protocol version 0.",
            _set_byte(status, 0, 0x01),
            0,
            "unsupported_version",
        ),
        (
            "hop_reserved_bits",
            "Hop bits 4 to 7 must be zero.",
            _set_byte(status, 8, 0x18),
            0,
            "reserved_bits",
        ),
        (
            "hop_count_over_limit",
            "hop_count 3 with hop_limit 2.",
            _set_byte(status, 8, 0x0B),
            0,
            "hop_fields",
        ),
        (
            "hop_limit_3",
            "hop_limit 3 is above the protocol limit.",
            _set_byte(status, 8, 0x0C),
            0,
            "hop_fields",
        ),
        ("wrong_network", "net_id 2 on network 1.", _set_byte(status, 1, 2), 0, "wrong_network"),
        (
            "uplink_to_tracker",
            "STATUS addressed to a tracker instead of the command post.",
            _reseal(Header(MsgType.STATUS, NET_ID, 2, 5, 4096, 0, 2, 2), TYPICAL_STATUS.encode()),
            0,
            "sender_or_direction",
        ),
        (
            "uplink_broadcast",
            "dst 0xFF is never valid: there is no shared key.",
            _reseal(
                Header(MsgType.STATUS, NET_ID, 2, 0xFF, 4096, 0, 2, 2), TYPICAL_STATUS.encode()
            ),
            0,
            "sender_or_direction",
        ),
        (
            "downlink_type_at_pi",
            "A COMMAND arriving at the Pi is not an uplink type.",
            command,
            0,
            "sender_or_direction",
        ),
        (
            "unknown_src",
            "STATUS from tracker 9, which is not in the keystore (unknown or disabled).",
            encode_packet(_up(MsgType.STATUS, 9, 1), TYPICAL_STATUS, test_key(9)),
            0,
            "sender_or_direction",
        ),
        (
            "aad_changed_net_id",
            "net_id changed in flight (checked without a network filter).",
            _set_byte(status, 1, 7),
            0,
            "auth_failed",
        ),
        (
            "aad_changed_src",
            "src changed to another provisioned tracker.",
            _set_byte(status, 2, 3),
            0,
            "auth_failed",
        ),
        ("aad_changed_counter", "Counter byte 0 changed.", _flip(status, 4), 0, "auth_failed"),
        (
            "aad_changed_counter_high",
            "Counter byte 3 changed.",
            _flip(status, 7, 0x80),
            0,
            "auth_failed",
        ),
        (
            "aad_changed_type",
            "STATUS relabelled as MAN_DOWN fails the length check for its new type.",
            _set_byte(status, 0, 0x23),
            0,
            "trailing_bytes",
        ),
        ("body_changed", "One ciphertext bit flipped.", _flip(status, 12), 0, "auth_failed"),
        ("tag_changed", "One tag bit flipped.", _flip(status, len(status) - 1), 0, "auth_failed"),
        (
            "wrong_key",
            "Sealed with tracker 3's key but claiming to be from tracker 2.",
            encode_packet(_up(MsgType.STATUS, 2, 4096), TYPICAL_STATUS, test_key(3)),
            0,
            "auth_failed",
        ),
        (
            "uplink_sealed_with_downlink_nonce",
            "STATUS sealed with the downlink direction byte.",
            _reseal(_up(MsgType.STATUS, 2, 4096), TYPICAL_STATUS.encode(), Direction.DOWNLINK),
            0,
            "auth_failed",
        ),
        (
            "downlink_sealed_with_uplink_nonce",
            "COMMAND sealed with the uplink direction byte, opened by tracker 2.",
            _reseal(
                _down(MsgType.COMMAND, 2, 813),
                CommandBody(9, 3, b"Hold at checkpoint B").encode(),
                Direction.UPLINK,
            ),
            2,
            "auth_failed",
        ),
        (
            "status_fix_flag_without_time",
            "Authenticated STATUS with FIX_VALID set and fix_time 0.",
            _reseal(
                _up(MsgType.STATUS, 2, 4096),
                StatusBody(0, 0, 0, 0, 0, 0, 0, StatusFlag.FIX_VALID).encode(),
            ),
            0,
            "body_invalid",
        ),
        (
            "status_latitude_out_of_range",
            "Authenticated STATUS with a latitude beyond 90 degrees.",
            _reseal(
                _up(MsgType.STATUS, 2, 4096),
                StatusBody(1794787200, 900000001, 0, 0, 9, 8, 4000, StatusFlag.FIX_VALID).encode(),
            ),
            0,
            "body_invalid",
        ),
        (
            "sos_event_id_zero",
            "Event IDs start at 1.",
            _reseal(
                _up(MsgType.SOS, 2, 4127), UrgentBody(0, 1, 0, 0, 0, StatusFlag.SOS_ACTIVE).encode()
            ),
            0,
            "body_invalid",
        ),
        (
            "command_ack_unknown_result",
            "COMMAND_ACK result 2 is not defined.",
            _reseal(_up(MsgType.COMMAND_ACK, 2, 4130), bytes((9, 0, 2))),
            0,
            "body_invalid",
        ),
        (
            "command_text_len_mismatch",
            "text_len 21 for 20 bytes of text.",
            _reseal(_down(MsgType.COMMAND, 2, 813), bytes((9, 0, 3, 21)) + b"Hold at checkpoint B"),
            2,
            "body_invalid",
        ),
        (
            "event_ack_wrong_event_type",
            "EVENT_ACK event_type must be SOS or MAN_DOWN.",
            _reseal(_down(MsgType.EVENT_ACK, 2, 812), bytes((17, 0, MsgType.STATUS))),
            2,
            "body_invalid",
        ),
    ]
    out: list[Json] = []
    for name, note, packet, receiver, reason in cases:
        out.append(
            {
                "name": name,
                "note": note,
                "receiver": receiver,
                "expected_net_id": None if name == "aad_changed_net_id" else NET_ID,
                "key_hex": test_key(2 if receiver == 0 else receiver).hex(),
                "packet_hex": packet.hex(),
                "expected_reason": reason,
            }
        )
    return out


def check_negative(vector: Json) -> str:
    """Runs one negative vector through the reference receiver; returns the reject reason."""
    from fireteam_link.protocol.packet import decode_packet

    packet = bytes.fromhex(vector["packet_hex"])
    net_id = vector["expected_net_id"]
    try:
        if vector["receiver"] == 0:
            keys = {2: test_key(2), 3: test_key(3)}  # trackers 2 and 3 are enabled
            if net_id is None:
                net_id = packet[1] if len(packet) > 1 else NET_ID
            receive_uplink(packet, keys, net_id)
        else:
            decode_packet(packet, bytes.fromhex(vector["key_hex"]), net_id)
    except Malformed as err:
        return err.reason
    return "accepted"


def relay_metadata_vectors() -> list[Json]:
    """Changing hop fields keeps authentication; changing any end-to-end field breaks it."""
    original = encode_packet(_up(MsgType.STATUS, 2, 4096), TYPICAL_STATUS, test_key(2))
    out: list[Json] = [
        {
            "name": "relayed_copy_authenticates",
            "change": "hop_count 0 -> 1, last_hop 2 -> 3, as tracker 3 relays it",
            "packet_hex": relayed_copy(original, 3).hex(),
            "expected": "accepted",
        },
        {
            "name": "forged_hop_fields_authenticate",
            "change": "hop byte and last_hop rewritten (hop_count 2, last_hop 0x99)",
            "packet_hex": (original[:8] + bytes((0x0A, 0x99)) + original[10:]).hex(),
            "expected": "accepted",
        },
    ]
    fields = [("ver_type", 0, 0x40), ("net_id", 1, 0x01), ("src", 2, 0x01), ("dst", 3, 0x01)]
    fields += [(f"counter_byte_{i}", 4 + i, 0x01) for i in range(4)]
    for field_name, index, mask in fields:
        out.append(
            {
                "name": f"changed_{field_name}_fails",
                "change": f"{field_name} XOR 0x{mask:02x}",
                "packet_hex": _flip(original, index, mask).hex(),
                "expected": "auth_failed",
            }
        )
    for index in range(10, len(original)):
        part = "body" if index < len(original) - 16 else "tag"
        out.append(
            {
                "name": f"changed_{part}_byte_{index}_fails",
                "change": f"byte {index} XOR 0x01",
                "packet_hex": _flip(original, index).hex(),
                "expected": "auth_failed",
            }
        )
    for v in out:
        v["key_hex"] = test_key(2).hex()
        v["direction"] = "UPLINK"
    return out


def check_relay_metadata(vector: Json) -> str:
    """Tag check only, as the Pi does at step 4, ignoring earlier structural checks."""
    from cryptography.exceptions import InvalidTag

    from fireteam_link.protocol.crypto import open_packet

    try:
        open_packet(
            bytes.fromhex(vector["key_hex"]), Direction.UPLINK, bytes.fromhex(vector["packet_hex"])
        )
    except InvalidTag:
        return "auth_failed"
    return "accepted"


def nonce_vectors() -> list[Json]:
    cases = [
        (Direction.UPLINK, 1, 2, 0, 1, "uplink, first counter"),
        (Direction.UPLINK, 1, 2, 0, 0xFF, "uplink, counter byte 0 full"),
        (Direction.UPLINK, 1, 2, 0, 0x100, "uplink, carry into byte 1"),
        (Direction.UPLINK, 1, 0xFD, 0, 0x01020304, "uplink, byte order"),
        (Direction.UPLINK, 0xFF, 0xFD, 0, 0xFFFFFFFF, "uplink, last counter"),
        (Direction.DOWNLINK, 1, 0, 2, 1, "downlink, first counter"),
        (Direction.DOWNLINK, 1, 0, 2, 0x100, "downlink, carry into byte 1"),
        (Direction.DOWNLINK, 1, 0, 0xFD, 0xFFFFFFFF, "downlink, last counter"),
    ]
    return [
        {
            "note": note,
            "direction": d.name,
            "net_id": net,
            "src": src,
            "dst": dst,
            "counter": ctr,
            "nonce_hex": build_nonce(d, net, src, dst, ctr).hex(),
        }
        for d, net, src, dst, ctr, note in cases
    ]


def cross_key_vectors() -> list[Json]:
    """Every pair of distinct test keys: a packet sealed under one never opens under another."""
    devices = [1, 2, 3, 0xFD]
    out: list[Json] = []
    for sealer in devices:
        packet = encode_packet(_up(MsgType.STATUS, sealer, 100), TYPICAL_STATUS, test_key(sealer))
        for opener in devices:
            out.append(
                {
                    "sealed_by": sealer,
                    "opened_with": opener,
                    "key_hex": test_key(opener).hex(),
                    "packet_hex": packet.hex(),
                    "expected": "accepted" if sealer == opener else "auth_failed",
                }
            )
    return out


def packets_file() -> Json:
    return {
        "description": (
            "LoRa packet vectors (decisions 0002, 0007, 0008, 0010). Keys are test-only. "
            "positive: encode header and body with the key; the result must equal packet_hex, "
            "and decoding packet_hex must give the header and body back. negative: the receiver "
            "must reject packet_hex with expected_reason (receiver 0 is the Pi, whose keystore "
            "enables trackers 2 and 3; otherwise the tracker with that ID and key_hex). "
            "relay_metadata: tag check only. cross_key: tag check only."
        ),
        "generator": GENERATOR,
        "positive": positive_packets(),
        "negative": negative_packets(),
        "relay_metadata": relay_metadata_vectors(),
        "cross_key": cross_key_vectors(),
    }


def nonces_file() -> Json:
    return {
        "description": (
            "AES-GCM nonce construction (decision 0008): direction, net_id, src, dst, four zero "
            "bytes, then the counter little-endian. The AAD is the first 8 header bytes."
        ),
        "generator": GENERATOR,
        "vectors": nonce_vectors(),
    }


# Frames ------------------------------------------------------------------------------------


def _frame(name: str, frame_type: int, seq: int, payload: bytes, note: str = "") -> Json:
    return {
        "name": name,
        "note": note,
        "frame_type": FrameType(frame_type).name,
        "seq": seq,
        "payload_hex": payload.hex(),
        "encoded_hex": encode_frame(frame_type, seq, payload).hex(),
    }


def frame_encode_vectors() -> list[Json]:
    status = encode_packet(_up(MsgType.STATUS, 2, 4096), TYPICAL_STATUS, test_key(2))
    command = encode_packet(
        _down(MsgType.COMMAND, 2, 813), CommandBody(9, 3, b"Hold at checkpoint B"), test_key(2)
    )
    sos = encode_packet(
        _up(MsgType.SOS, 2, 4127, hop_count=1, last_hop=3), URGENT_SOS_RETRY, test_key(2)
    )
    event_ack = encode_packet(
        _down(MsgType.EVENT_ACK, 2, 812), EventAckBody(17, MsgType.SOS), test_key(2)
    )
    v = [
        _frame(
            "radio_rx_status",
            FrameType.RADIO_RX,
            7,
            RadioRx(-874, 29, -1200, 3600000, status).encode(),
        ),
        _frame(
            "radio_rx_sos_relayed",
            FrameType.RADIO_RX,
            8,
            RadioRx(-874, 29, -1150, 3601234, sos).encode(),
            "packets.json sos_relayed_retry as the gateway hears it",
        ),
        _frame("radio_tx_command", FrameType.RADIO_TX, 3, RadioTx(42, command).encode()),
        _frame(
            "radio_tx_event_ack_sos",
            FrameType.RADIO_TX,
            4,
            RadioTx(43, event_ack).encode(),
            "packets.json event_ack_sos on its way to the gateway",
        ),
        _frame(
            "tx_result_event_ack_sos",
            FrameType.TX_RESULT,
            5,
            TxResult(43, TxStatus.OK, 57).encode(),
            "The gateway's answer to radio_tx_event_ack_sos: sent, 57 ms on air",
        ),
        _frame("hello", FrameType.HELLO, 0, Hello(0xA1B2C3D4, 0, 1, 0, 1).encode()),
        _frame("heartbeat", FrameType.HEARTBEAT, 9, Heartbeat(1200, 3, 40, 1, 0, 2).encode()),
        _frame("log", FrameType.LOG, 10, b"I (1234) radio: FL1 ready"),
        _frame("hello_req", FrameType.HELLO_REQ, 0, b""),
    ]
    v += [
        _frame(f"tx_result_{s.name.lower()}", FrameType.TX_RESULT, 4, TxResult(42, s, 113).encode())
        for s in TxStatus
    ]
    lengths = [0, 1, 2, 249, 250, 251, 252, 253, 254, 255]
    v += [
        _frame(
            f"len_{n}_nonzero",
            FrameType.LOG,
            n % 256,
            bytes((i % 255) + 1 for i in range(n)),
            "COBS block boundaries: raw length is payload + 4",
        )
        for n in lengths
    ]
    v += [
        _frame(
            "len_255_all_zero", FrameType.LOG, 0, bytes(255), "Every payload byte is the delimiter."
        ),
        _frame("len_255_all_ff", FrameType.LOG, 0xFF, b"\xff" * 255, "No zero bytes at all."),
        _frame(
            "alternating_zero",
            FrameType.LOG,
            0,
            bytes(0 if i % 2 else 0xAA for i in range(255)),
            "A delimiter every other byte.",
        ),
        _frame(
            "seq_zero_type_zero_bytes",
            FrameType.HELLO_REQ,
            0,
            b"",
            "type, seq, and CRC bytes are COBS-escaped too.",
        ),
    ]
    return v


def _stream_case(name: str, note: str, chunks: list[bytes]) -> Json:
    decoder = FrameDecoder()
    frames: list[Json] = []
    for chunk in chunks:
        for f in decoder.feed(chunk):
            frames.append({"frame_type": f.type.name, "seq": f.seq, "payload_hex": f.payload.hex()})
    s = decoder.stats
    return {
        "name": name,
        "note": note,
        "chunks_hex": [c.hex() for c in chunks],
        "expected_frames": frames,
        "expected_stats": {
            "frames": s.frames,
            "crc_errors": s.crc_errors,
            "cobs_errors": s.cobs_errors,
            "short_frames": s.short_frames,
            "overflows": s.overflows,
            "unknown_types": s.unknown_types,
        },
    }


def frame_stream_vectors() -> list[Json]:
    a = encode_frame(FrameType.HELLO, 0, Hello(0xA1B2C3D4, 0, 1, 0, 1).encode())
    b = encode_frame(FrameType.LOG, 1, b"after")
    big = encode_frame(FrameType.LOG, 2, bytes(255))
    bad_crc = bytearray(a)
    bad_crc[-2] ^= 0x01
    corrupt_byte = bytearray(b)
    corrupt_byte[3] ^= 0x10
    unknown = encode_frame(0x7F, 0, b"x")
    return [
        _stream_case("two_frames_one_read", "Back to back frames in a single read.", [a + b]),
        _stream_case(
            "split_every_byte", "A frame arriving one byte per read.", [bytes((x,)) for x in a + b]
        ),
        _stream_case(
            "split_mid_frame",
            "A frame split across three reads.",
            [a[:3], a[3:7], a[7:] + b[:2], b[2:]],
        ),
        _stream_case("max_frame_then_frame", "The largest frame, then a normal one.", [big + b]),
        _stream_case(
            "corrupted_crc_then_valid", "A CRC failure loses only that frame.", [bytes(bad_crc) + b]
        ),
        _stream_case(
            "corrupted_byte_then_valid", "A changed byte inside a frame.", [bytes(corrupt_byte) + a]
        ),
        _stream_case(
            "boot_garbage_then_valid",
            "ROM bootloader text before the first frame, then a frame.",
            [b"ESP-ROM:esp32s3-20210327\r\nrst:0x1 (POWERON)\r\n\x00" + a],
        ),
        _stream_case(
            "garbage_between_frames",
            "Random bytes between two frames.",
            [a + b"\x13\x37\xff\x10\x00" + b],
        ),
        _stream_case(
            "oversize_then_valid",
            "300 bytes without a delimiter are discarded; the next frame survives.",
            [bytes(range(1, 151)) * 2, b"\x00" + a],
        ),
        _stream_case(
            "missing_delimiter_then_valid",
            "Two frames run together (lost delimiter) are dropped as one; the next survives.",
            [a[:-1] + b[:-1] + b"\x00", b],
        ),
        _stream_case(
            "empty_frames_ignored",
            "Repeated delimiters are not frames.",
            [b"\x00\x00\x00" + a + b"\x00"],
        ),
        _stream_case(
            "short_frame", "A frame shorter than type, seq, and CRC.", [b"\x03\x01\x02\x00" + a]
        ),
        _stream_case(
            "invalid_cobs_code",
            "A COBS code running past the end of the frame.",
            [b"\x09\x01\x02\x00" + b],
        ),
        _stream_case(
            "unknown_frame_type",
            "A valid frame with an undefined type is counted and dropped.",
            [unknown + a],
        ),
    ]


def frames_file() -> Json:
    return {
        "description": (
            "Gateway serial framing (decision 0003). encode: frame_type, seq, and payload must "
            "encode to encoded_hex (including the trailing 0x00), and decode back. stream: feeding "
            "the chunks to one decoder in order must yield expected_frames and expected_stats."
        ),
        "generator": GENERATOR,
        "encode": frame_encode_vectors(),
        "stream": frame_stream_vectors(),
    }


# Replay windows ----------------------------------------------------------------------------


def _replay_case(
    name: str, note: str, counters: list[int], start: tuple[int, int] = (0, 0)
) -> Json:
    w = ReplayWindow(highest=start[0], seen=start[1])
    steps = []
    for c in counters:
        steps.append({"counter": c, "expected": str(w.check_and_accept(c))})
    return {
        "name": name,
        "note": note,
        "initial": {"highest": start[0], "seen_hex": f"{start[1]:016x}"},
        "steps": steps,
        "final": {"highest": w.highest, "seen_hex": f"{w.seen:016x}"},
    }


def replay_file() -> Json:
    top = 0xFFFFFFFF
    cases = [
        _replay_case("in_order", "Counters 1 to 5 in order.", [1, 2, 3, 4, 5]),
        _replay_case("counter_zero_is_stale", "Counters start at 1.", [0, 1, 0]),
        _replay_case(
            "duplicate_copy", "Direct and relayed copies of one transmission.", [10, 10, 11, 10, 11]
        ),
        _replay_case(
            "reordered_within_window",
            "A relayed copy of N arrives after N+1 and N+3.",
            [20, 21, 23, 22, 21],
        ),
        _replay_case(
            "window_edges",
            "With highest 100: age 63 is new, age 64 is stale, then duplicate at age 63.",
            [100, 37, 36, 37],
        ),
        _replay_case(
            "forward_jump_inside_window",
            "A jump of 63 keeps the old bits.",
            [1, 2, 65, 2, 3, 1],
        ),
        _replay_case(
            "forward_jump_exactly_window",
            "A jump of 64 clears every old bit: the previous highest becomes stale.",
            [1, 65, 1, 2],
        ),
        _replay_case(
            "large_forward_jump",
            "A jump of 100,000 after a long silence; everything older is stale.",
            [5, 100005, 5, 100004, 99942, 99941],
        ),
        _replay_case(
            "top_of_counter_space",
            "Counters never wrap: after 0xFFFFFFFF a low counter is stale.",
            [top - 64, top - 1, top, top, 1, top - 2],
        ),
        _replay_case(
            "restored_after_restart",
            "State persisted before a restart (highest 4000, bits 0 and 2) still rejects replays.",
            [4000, 3998, 3999, 3998, 4001, 3937, 3936],
            start=(4000, 0b101),
        ),
    ]
    return {
        "description": (
            "Replay window (decision 0009): 64-entry sliding window per device and direction. "
            "Apply each step in order to a window starting at initial: expected is new, "
            "duplicate, or stale, and new values are accepted. final is the state after all steps."
        ),
        "generator": GENERATOR,
        "window": REPLAY_WINDOW,
        "cases": cases,
    }


# Relay -------------------------------------------------------------------------------------


def relay_file() -> Json:
    def pkt(src: int, dst: int, counter: int, hop_count: int = 0, net_id: int = NET_ID) -> bytes:
        h = Header(
            MsgType.STATUS if dst == 0 else MsgType.EVENT_ACK,
            net_id,
            src,
            dst,
            counter,
            hop_count,
            2,
            src,
        )
        body: Body = TYPICAL_STATUS if dst == 0 else EventAckBody(1, MsgType.SOS)
        return encode_packet(h, body, test_key(src if src else dst))

    scenarios: list[tuple[str, str, list[tuple[bytes, int]]]] = [
        (
            "relays_other_tracker_uplink",
            "Tracker 1's status, heard by relay 3.",
            [(pkt(1, 0, 10), 0)],
        ),
        ("relays_downlink_for_other", "An EVENT_ACK for tracker 1.", [(pkt(0, 1, 10), 0)]),
        ("own_packet", "Its own transmission echoed back.", [(pkt(3, 0, 10), 0)]),
        ("addressed_to_self", "A downlink for the relay itself.", [(pkt(0, 3, 10), 0)]),
        ("wrong_network", "net_id 2 is another team.", [(pkt(1, 0, 10, net_id=2), 0)]),
        ("malformed", "A truncated packet.", [(pkt(1, 0, 10)[:30], 0)]),
        ("hop_limit_reached", "hop_count 2 equals hop_limit 2.", [(pkt(1, 0, 10, hop_count=2), 0)]),
        ("one_hop_already", "hop_count 1 is below the limit.", [(pkt(1, 0, 10, hop_count=1), 0)]),
        (
            "seen_cache_hit",
            "The same transmission heard twice.",
            [(pkt(1, 0, 10), 0), (pkt(1, 0, 10), 500)],
        ),
        (
            "new_counter_is_new_transmission",
            "A retry with a new counter is relayed again.",
            [(pkt(1, 0, 10), 0), (pkt(1, 0, 11), 2000)],
        ),
        (
            "seen_cache_ttl",
            "After 30 s the entry expires and a replayed copy is relayed again.",
            [
                (pkt(1, 0, 10), 0),
                (pkt(1, 0, 10), SEEN_CACHE_TTL_MS - 1),
                (pkt(1, 0, 10), SEEN_CACHE_TTL_MS),
            ],
        ),
        (
            "seen_cache_capacity",
            "33 distinct transmissions evict the oldest, which is then relayed again.",
            [(pkt(1, 0, 100 + i), 2000 * i) for i in range(SEEN_CACHE_ENTRIES + 1)]
            + [(pkt(1, 0, 100), 2000 * SEEN_CACHE_ENTRIES + 1)],
        ),
        (
            "rate_limit",
            "Seven packets at once: the bucket of 6 refuses the seventh, then refills at 1/s.",
            [(pkt(1, 0, 200 + i), 0) for i in range(7)]
            + [(pkt(1, 0, 300), 999), (pkt(1, 0, 301), 1000)],
        ),
        (
            "rate_limit_per_pair",
            "The bucket is per (src, dst): another sender is unaffected.",
            [(pkt(1, 0, 400 + i), 0) for i in range(7)] + [(pkt(2, 0, 400), 0)],
        ),
    ]
    out = []
    for name, note, steps in scenarios:
        relay = Relay(self_id=3, net_id=NET_ID)
        out.append(
            {
                "name": name,
                "note": note,
                "steps": [
                    {"now_ms": now, "packet_hex": p.hex(), "expected": str(relay.check(p, now))}
                    for p, now in steps
                ],
            }
        )
    return {
        "description": (
            "Relay eligibility (decisions 0005, 0010) for relay tracker 3 on network 1. Rules in "
            "order: header valid for the network; not its own, not addressed to it, not broadcast; "
            "hop_count below hop_limit and hop_limit at most 2; not in the seen cache (32 entries, "
            "30 s); a token in the (src, dst) bucket of 6 refilling at 1 per second. Each scenario "
            "starts from an empty relay and applies steps in order."
        ),
        "generator": GENERATOR,
        "relay_id": 3,
        "net_id": NET_ID,
        "scenarios": out,
    }


# Logical IDs -------------------------------------------------------------------------------


def _event_id_script() -> Json:
    """Boots, takes IDs, reboots mid-block, and wraps; records what a tracker must produce."""
    nvs = FakeNvs()
    steps: list[Json] = []

    def boot(key_ver: int) -> EventIds:
        ids = EventIds(nvs, key_ver)
        ids.init()
        steps.append(
            {
                "op": "boot",
                "key_ver": key_ver,
                "expected_next": ids.next,
                "expected_mark": nvs.durable["ev_mark"],
            }
        )
        return ids

    def take(ids: EventIds, n: int) -> None:
        taken = []
        for _ in range(n):
            taken.append(ids.take())
            if ids.refill_requested:
                ids.reserve_block()
        steps.append(
            {
                "op": "take",
                "count": n,
                "expected_ids": taken,
                "expected_mark": nvs.durable["ev_mark"],
            }
        )

    ids = boot(1)
    take(ids, 5)
    ids = boot(1)  # restart: the rest of the block (6..16) is skipped
    take(ids, 20)
    nvs.durable["ev_mark"] = 0xFFFA  # jump ahead to show the wrap without 65,000 steps
    steps.append({"op": "set_stored_mark", "value": 0xFFFA})
    ids = boot(1)
    take(ids, 10)
    ids = boot(2)  # new key: IDs start again at 1
    take(ids, 3)
    return {
        "name": "event_id_blocks_restarts_wrap",
        "note": (
            "Blocks of 16 reserved in NVS; a background refill when fewer than 4 remain; a restart "
            "resumes from the stored mark; IDs wrap from 65535 to 1, skipping 0; a new key_ver "
            "restarts at 1."
        ),
        "steps": steps,
    }


def _recency_cases() -> Json:
    reg = UrgentEventRegistry()
    h = EVENT_RETRY_HORIZON_MS
    events = [
        (2, 3, 17, "SOS", 0, "first copy"),
        (2, 3, 17, "SOS", 2_000, "retry 2 s later"),
        (2, 3, 17, "SOS", 2_000, "a second copy at the same time"),
        (2, 3, 17, "SOS", 2_000 + h - 1, "just under 10 minutes after the previous copy"),
        (2, 3, 17, "SOS", 2_000 + 2 * h - 1, "retries keep extending the horizon"),
        (2, 3, 17, "SOS", 2_000 + 3 * h - 1, "exactly 10 minutes after the previous copy: new"),
        (2, 3, 18, "MAN_DOWN", 5_000, "another ID from the same tracker"),
        (3, 3, 17, "SOS", 5_000, "the same ID from another tracker"),
        (2, 4, 17, "SOS", 6_000, "the same ID under a new key_ver"),
        (2, 3, 1, "SOS", 10_000, "ID 1 after a wrap, first seen"),
        (2, 3, 1, "SOS", 10_000 + h + 5_000, "ID 1 reused after the wrap, 10 min later: new"),
    ]
    out = []
    for dev, key_ver, event_id, kind, t, note in events:
        verdict = reg.record(dev, key_ver, event_id, MsgType[kind], t)
        out.append(
            {
                "note": note,
                "dev_id": dev,
                "key_ver": key_ver,
                "event_id": event_id,
                "event_type": kind,
                "received_at_ms": t,
                "expected": str(verdict),
                "send_event_ack": True,
            }
        )
    return {"name": "urgent_recency_rule", "horizon_ms": h, "copies": out}


def _command_window_cases() -> Json:
    win = TrackerCommandWindow()
    seq = [1, 2, 2, 4, 3, 3, 70, 6, 7, 6, 70, 71]
    out = []
    for cmd_id in seq:
        o = win.receive(cmd_id)
        out.append({"cmd_id": cmd_id, "expected_result": o.result.name, "show": o.show})
    return {
        "name": "tracker_command_window",
        "note": (
            "64-entry window over accepted cmd_id values: new IDs are shown and acknowledged with "
            "ACCEPTED; repeats and IDs below the window get DUPLICATE and are not shown."
        ),
        "window": COMMAND_ID_WINDOW,
        "steps": out,
    }


def _outbox_allocation_cases() -> Json:
    alloc = CommandIdAllocator()
    order = [(2, 3), (2, 3), (1, 1), (2, 3), (2, 4), (1, 1)]
    return {
        "name": "outbox_cmd_id_allocation",
        "note": "cmd_id per recipient and key_ver, starting at 1, one per command.",
        "steps": [
            {"dev_id": d, "key_ver": k, "expected_cmd_id": alloc.allocate(d, k)} for d, k in order
        ],
    }


def ids_file() -> Json:
    return {
        "description": (
            "Logical message IDs (decision 0011): event ID block reservation across restarts and "
            "wrap, the Pi's 10-minute recency rule, the tracker's cmd_id window, and the outbox's "
            "cmd_id allocation."
        ),
        "generator": GENERATOR,
        "cases": [
            _event_id_script(),
            _recency_cases(),
            _command_window_cases(),
            _outbox_allocation_cases(),
        ],
    }


# Ordering ----------------------------------------------------------------------------------


def ordering_file() -> Json:
    F = StatusFlag

    def st(
        counter: int,
        fix_time: int,
        lat: int,
        t: int,
        flags: StatusFlag = F.FIX_VALID,
        battery: int = 4000,
        key_ver: int = 1,
    ) -> Sample:
        return Sample(
            MsgType.STATUS, key_ver, counter, t, flags, fix_time, lat, -740000000, battery
        )

    def urgent(
        kind: MsgType, counter: int, fix_time: int, lat: int, t: int, event_id: int = 17
    ) -> Sample:
        active = F.SOS_ACTIVE if kind is MsgType.SOS else F.MAN_DOWN_ACTIVE
        return Sample(kind, 1, counter, t, active, fix_time, lat, -740000000, None, event_id)

    scenarios: list[tuple[str, str, list[Sample]]] = [
        (
            "late_relayed_status",
            "Status 11 (newer fix) arrives directly before relayed status 10 (older fix).",
            [
                st(9, 1000, 405000000, 0),
                st(11, 1020, 405000200, 20_000),
                st(10, 1010, 405000100, 20_400),
            ],
        ),
        (
            "sos_with_older_fix",
            "An SOS carrying a last-known fix older than the marker: trail only, marker stays.",
            [
                st(9, 1000, 405000000, 0),
                st(10, 1010, 405000100, 10_000),
                urgent(MsgType.SOS, 11, 1005, 405000050, 11_000),
            ],
        ),
        (
            "equal_sample_times",
            "The same fix reported again: no new trail point, no marker move.",
            [st(9, 1000, 405000000, 0), st(10, 1000, 405000000, 10_000)],
        ),
        (
            "no_fix_update",
            "A status without a fix keeps the last position and still refreshes last-seen.",
            [st(9, 1000, 405000000, 0), st(10, 0, 0, 10_000, flags=F(0), battery=3900)],
        ),
        (
            "first_fix",
            "The first valid fix sets the marker.",
            [st(1, 0, 0, 0, flags=F(0)), st(2, 1000, 405000000, 10_000)],
        ),
        (
            "late_status_keeps_newer_battery",
            "A late relayed status must not overwrite the battery and flags of a newer one.",
            [
                st(11, 1020, 405000200, 0, battery=3800),
                st(10, 1010, 405000100, 400, battery=3950, flags=F.FIX_VALID | F.MOVING),
            ],
        ),
        (
            "new_key_ver_is_newer",
            "After re-provisioning, counter 1 under key_ver 2 is newer than any under key_ver 1.",
            [
                st(5000, 1000, 405000000, 0, key_ver=1),
                st(1, 1010, 405000100, 10_000, key_ver=2, battery=4100),
            ],
        ),
        (
            "sos_cleared_by_newer_status",
            "The wearer's 3 s hold sends a status without SOS_ACTIVE: the alert clears.",
            [urgent(MsgType.SOS, 20, 1000, 405000000, 0), st(21, 1010, 405000100, 3_000)],
        ),
        (
            "older_status_cannot_clear_sos",
            "A status sent before the SOS but delivered after it does not clear the alert.",
            [urgent(MsgType.SOS, 20, 1000, 405000000, 0), st(19, 995, 404999900, 400)],
        ),
        (
            "status_still_active_keeps_alert",
            "A newer status that still shows SOS_ACTIVE keeps the alert.",
            [
                urgent(MsgType.SOS, 20, 1000, 405000000, 0),
                st(21, 1010, 405000100, 3_000, flags=F.FIX_VALID | F.SOS_ACTIVE),
            ],
        ),
        (
            "man_down_cleared_by_newer_status",
            "Man-down clears the same way; an SOS raised meanwhile stays active.",
            [
                urgent(MsgType.MAN_DOWN, 30, 1000, 405000000, 0, event_id=5),
                urgent(MsgType.SOS, 31, 1000, 405000000, 1_000, event_id=6),
                st(32, 1010, 405000100, 5_000, flags=F.FIX_VALID | F.SOS_ACTIVE),
            ],
        ),
    ]
    out = []
    for name, note, samples in scenarios:
        model = TrackerModel()
        steps = []
        for s in samples:
            r = model.apply(s)
            steps.append(
                {
                    "message": {
                        "type": s.type.name,
                        "key_ver": s.key_ver,
                        "counter": s.counter,
                        "received_at_ms": s.received_at_ms,
                        "flags": _flag_names(s.flags),
                        "fix_time": s.fix_time,
                        "lat_e7": s.lat_e7,
                        "lon_e7": s.lon_e7,
                        "battery_mv": s.battery_mv,
                    },
                    "expected": {
                        "position": str(r.position),
                        "marker_moved": r.marker_moved,
                        "trail_point_added": r.trail_point_added,
                        "geofences_evaluated": r.geofences_evaluated,
                        "last_seen_refreshed": r.last_seen_refreshed,
                        "fields_applied": r.fields_applied,
                        "alerts_cleared": list(r.alerts_cleared),
                    },
                }
            )
        out.append(
            {
                "name": name,
                "note": note,
                "steps": steps,
                "final": {
                    "marker": None
                    if model.marker is None
                    else {
                        "fix_time": model.marker[0],
                        "lat_e7": model.marker[1],
                        "lon_e7": model.marker[2],
                    },
                    "trail_fix_times": sorted(model.trail),
                    "last_seen_at_ms": model.last_seen_at_ms,
                    "battery_mv": model.battery_mv,
                    "flags": _flag_names(model.flags),
                    "active_alerts": sorted(model.active_alerts),
                },
            }
        )
    return {
        "description": (
            "Ordering of delayed and out-of-order samples (decision 0012, refined by 0015). Every "
            "message is authenticated and fresh. Positions are ordered by fix_time; battery, "
            "flags, and motion mode by (key_ver, counter); SOS and man-down alerts clear only on a "
            "newer status without the active flag. Each scenario starts with an empty tracker."
        ),
        "generator": GENERATOR,
        "scenarios": out,
    }


# Writing -----------------------------------------------------------------------------------

FILES: dict[str, Callable[[], Json]] = {
    "packets.json": packets_file,
    "nonces.json": nonces_file,
    "frames.json": frames_file,
    "replay.json": replay_file,
    "relay.json": relay_file,
    "ids.json": ids_file,
    "ordering.json": ordering_file,
}


def render(builder: Callable[[], Json]) -> str:
    return json.dumps(builder(), indent=2, ensure_ascii=True) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="fail if any file would change")
    args = parser.parse_args(argv)
    stale = []
    for name, builder in FILES.items():
        path = args.out / name
        text = render(builder)
        if args.check:
            if not path.exists() or path.read_text() != text:
                stale.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
    if stale:
        print(f"Test vectors out of date: {', '.join(stale)}; regenerate them.", file=sys.stderr)
        return 1
    print(f"{'Checked' if args.check else 'Wrote'} {len(FILES)} files in {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
