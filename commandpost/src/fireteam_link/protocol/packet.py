"""LoRa packet codec (decisions 0001, 0002) with the receive checks of decision 0009.

Every multi-byte field is little-endian and written explicitly with `struct`, never by copying a
packed structure. Decoding failures raise `Malformed` with a named reason, so ingest can count
and log rejections by reason.
"""

import struct
from dataclasses import dataclass
from typing import Final

from cryptography.exceptions import InvalidTag

from fireteam_link.protocol.constants import (
    ADDR_COMMAND_POST,
    BODY_LEN,
    DOWNLINK_TYPES,
    HEADER_LEN,
    HOP_LIMIT,
    MAX_COMMAND_TEXT,
    MAX_PACKET_LEN,
    PROTOCOL_VERSION,
    TAG_LEN,
    TRACKER_ID_MAX,
    TRACKER_ID_MIN,
    UPLINK_TYPES,
    CommandAckResult,
    Direction,
    MsgType,
    StatusFlag,
)
from fireteam_link.protocol.crypto import open_packet, seal


class Malformed(ValueError):
    """A packet was rejected. `reason` is one of `REJECT_REASONS`."""

    def __init__(self, reason: str, detail: str = "") -> None:
        if reason not in REJECT_REASONS:
            raise ValueError(f"unknown reject reason {reason!r}")
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason


REJECT_REASONS: Final = frozenset(
    {
        "truncated",  # shorter than the header and tag, or than its type's body
        "trailing_bytes",  # longer than its type's body
        "unsupported_version",
        "unknown_type",
        "reserved_bits",  # hop bits 4 to 7 not zero
        "hop_fields",  # hop_count above hop_limit, or hop_limit above the protocol limit
        "wrong_network",
        "sender_or_direction",  # addressing does not match the type's direction
        "auth_failed",  # tag check failed: wrong key, wrong direction, or tampering
        "body_invalid",  # authenticated, but a field is out of range
    }
)

_HEADER: Final = struct.Struct("<BBBBIBB")
_STATUS: Final = struct.Struct("<IiiHBBHB")
_URGENT: Final = struct.Struct("<HBIiiB")
_EVENT_ACK: Final = struct.Struct("<HB")
_COMMAND_HEAD: Final = struct.Struct("<HBB")
_COMMAND_ACK: Final = struct.Struct("<HB")

assert _STATUS.size == BODY_LEN["STATUS"]
assert _URGENT.size == BODY_LEN["SOS"] == BODY_LEN["MAN_DOWN"]
assert _EVENT_ACK.size == BODY_LEN["EVENT_ACK"]
assert _COMMAND_HEAD.size == BODY_LEN["COMMAND_MIN"]
assert _COMMAND_ACK.size == BODY_LEN["COMMAND_ACK"]

LAT_E7_LIMIT: Final = 900_000_000
LON_E7_LIMIT: Final = 1_800_000_000


@dataclass(frozen=True)
class Header:
    type: MsgType
    net_id: int
    src: int
    dst: int
    counter: int
    hop_count: int = 0
    hop_limit: int = HOP_LIMIT
    last_hop: int = 0
    version: int = PROTOCOL_VERSION

    @property
    def direction(self) -> Direction:
        return Direction.UPLINK if self.type in UPLINK_TYPES else Direction.DOWNLINK

    def encode(self) -> bytes:
        for name, value in (("net_id", self.net_id), ("src", self.src), ("dst", self.dst)):
            if not 0 <= value <= 0xFF:
                raise ValueError(f"{name} out of range")
        if not 0 <= self.version <= 7 or not 0 <= self.type <= 31:
            raise ValueError("version or type out of range")
        if not 0 <= self.hop_count <= 3 or not 0 <= self.hop_limit <= 3:
            raise ValueError("hop fields out of range")
        return _HEADER.pack(
            (self.version << 5) | self.type,
            self.net_id,
            self.src,
            self.dst,
            self.counter,
            self.hop_count | (self.hop_limit << 2),
            self.last_hop,
        )


@dataclass(frozen=True)
class StatusBody:
    fix_time: int
    lat_e7: int
    lon_e7: int
    speed_cms: int
    hdop_x10: int
    sats: int
    battery_mv: int
    flags: StatusFlag

    def encode(self) -> bytes:
        return _STATUS.pack(
            self.fix_time,
            self.lat_e7,
            self.lon_e7,
            self.speed_cms,
            self.hdop_x10,
            self.sats,
            self.battery_mv,
            self.flags,
        )


@dataclass(frozen=True)
class UrgentBody:
    """Body of `SOS` and `MAN_DOWN`."""

    event_id: int
    attempt: int
    fix_time: int
    lat_e7: int
    lon_e7: int
    flags: StatusFlag

    def encode(self) -> bytes:
        return _URGENT.pack(
            self.event_id, self.attempt, self.fix_time, self.lat_e7, self.lon_e7, self.flags
        )


@dataclass(frozen=True)
class EventAckBody:
    event_id: int
    event_type: MsgType

    def encode(self) -> bytes:
        return _EVENT_ACK.pack(self.event_id, self.event_type)


@dataclass(frozen=True)
class CommandBody:
    cmd_id: int
    attempt: int
    text: bytes

    def encode(self) -> bytes:
        if len(self.text) > MAX_COMMAND_TEXT:
            raise ValueError("command text longer than 48 bytes")
        if not is_printable_ascii(self.text):
            raise ValueError("command text must be printable ASCII (0x20 to 0x7E)")
        return _COMMAND_HEAD.pack(self.cmd_id, self.attempt, len(self.text)) + self.text

    def display_text(self) -> str:
        """What the tracker shows: any byte outside 0x20 to 0x7E becomes '?'."""
        return "".join(chr(b) if 0x20 <= b <= 0x7E else "?" for b in self.text)


@dataclass(frozen=True)
class CommandAckBody:
    cmd_id: int
    result: CommandAckResult

    def encode(self) -> bytes:
        return _COMMAND_ACK.pack(self.cmd_id, self.result)


Body = StatusBody | UrgentBody | EventAckBody | CommandBody | CommandAckBody

_BODY_CLASS: Final[dict[MsgType, type]] = {
    MsgType.STATUS: StatusBody,
    MsgType.SOS: UrgentBody,
    MsgType.MAN_DOWN: UrgentBody,
    MsgType.EVENT_ACK: EventAckBody,
    MsgType.COMMAND: CommandBody,
    MsgType.COMMAND_ACK: CommandAckBody,
}


@dataclass(frozen=True)
class Packet:
    header: Header
    body: Body


def is_printable_ascii(text: bytes) -> bool:
    return all(0x20 <= b <= 0x7E for b in text)


def encode_packet(header: Header, body: Body, key: bytes) -> bytes:
    """Encodes the header and body, encrypts the body, and appends the GCM tag."""
    if not isinstance(body, _BODY_CLASS[header.type]):
        raise TypeError(f"{type(body).__name__} is not the body of {header.type.name}")
    packet = seal(key, header.direction, header.encode(), body.encode())
    if len(packet) > MAX_PACKET_LEN:
        raise ValueError("packet longer than the maximum")
    return packet


def parse_header(packet: bytes, expected_net_id: int | None = None) -> Header:
    """Step 1 of the receive order: structure, version, type, and length for the type.

    Never needs a key, so relays and the gateway-facing side can run it.
    """
    if len(packet) < HEADER_LEN + TAG_LEN:
        raise Malformed("truncated", f"{len(packet)} bytes")
    ver_type, net_id, src, dst, counter, hop, last_hop = _HEADER.unpack_from(packet)
    version, type_code = ver_type >> 5, ver_type & 0x1F
    if version != PROTOCOL_VERSION:
        raise Malformed("unsupported_version", str(version))
    try:
        msg_type = MsgType(type_code)
    except ValueError:
        raise Malformed("unknown_type", f"0x{type_code:02x}") from None
    if hop & 0xF0:
        raise Malformed("reserved_bits", f"hop=0x{hop:02x}")
    hop_count, hop_limit = hop & 0x03, (hop >> 2) & 0x03
    if hop_limit > HOP_LIMIT or hop_count > hop_limit:
        raise Malformed("hop_fields", f"count={hop_count} limit={hop_limit}")
    if expected_net_id is not None and net_id != expected_net_id:
        raise Malformed("wrong_network", str(net_id))
    _check_length(msg_type, packet)
    return Header(msg_type, net_id, src, dst, counter, hop_count, hop_limit, last_hop, version)


def _check_length(msg_type: MsgType, packet: bytes) -> None:
    body_len = len(packet) - HEADER_LEN - TAG_LEN
    if msg_type is MsgType.COMMAND:
        # text_len is encrypted, so only the bounds can be checked before decryption.
        low, high = BODY_LEN["COMMAND_MIN"], BODY_LEN["COMMAND_MAX"]
    else:
        low = high = BODY_LEN[msg_type.name]
    if body_len < low:
        raise Malformed("truncated", f"{msg_type.name} body {body_len} bytes")
    if body_len > high:
        raise Malformed("trailing_bytes", f"{msg_type.name} body {body_len} bytes")


def check_addressing(header: Header) -> None:
    """Step 2 without a keystore: the addressing must match the type's direction.

    Uplink types go from a tracker (0x01 to 0xFD) to the command post (0x00), downlink types the
    other way. Broadcast (0xFF) is never valid because there is no shared key.
    """
    if header.type in UPLINK_TYPES:
        ok = TRACKER_ID_MIN <= header.src <= TRACKER_ID_MAX and header.dst == ADDR_COMMAND_POST
    else:
        assert header.type in DOWNLINK_TYPES
        ok = header.src == ADDR_COMMAND_POST and TRACKER_ID_MIN <= header.dst <= TRACKER_ID_MAX
    if not ok:
        raise Malformed("sender_or_direction", f"{header.type.name} {header.src}->{header.dst}")


def decrypt_body(header: Header, packet: bytes, key: bytes) -> bytes:
    """Step 4: verifies the tag with the direction implied by the type."""
    try:
        return open_packet(key, header.direction, packet)
    except InvalidTag:
        raise Malformed("auth_failed") from None


def decode_body(header: Header, plaintext: bytes) -> Body:
    """Step 6: parses and range-checks an authenticated body."""
    body: Body
    match header.type:
        case MsgType.STATUS:
            fix_time, lat, lon, speed, hdop, sats, battery, flags = _STATUS.unpack(plaintext)
            body = StatusBody(fix_time, lat, lon, speed, hdop, sats, battery, StatusFlag(flags))
            _check_fix(body.flags, body.fix_time, body.lat_e7, body.lon_e7, carries_last_fix=False)
        case MsgType.SOS | MsgType.MAN_DOWN:
            event_id, attempt, fix_time, lat, lon, flags = _URGENT.unpack(plaintext)
            body = UrgentBody(event_id, attempt, fix_time, lat, lon, StatusFlag(flags))
            if event_id == 0 or attempt == 0:
                raise Malformed("body_invalid", "event_id and attempt start at 1")
            _check_fix(body.flags, fix_time, lat, lon, carries_last_fix=True)
        case MsgType.EVENT_ACK:
            event_id, event_type = _EVENT_ACK.unpack(plaintext)
            if event_type not in (MsgType.SOS, MsgType.MAN_DOWN) or event_id == 0:
                raise Malformed("body_invalid", f"event_type 0x{event_type:02x}")
            body = EventAckBody(event_id, MsgType(event_type))
        case MsgType.COMMAND:
            cmd_id, attempt, text_len = _COMMAND_HEAD.unpack_from(plaintext)
            text = plaintext[_COMMAND_HEAD.size :]
            if text_len != len(text):
                raise Malformed("body_invalid", f"text_len {text_len} for {len(text)} bytes")
            if cmd_id == 0 or attempt == 0:
                raise Malformed("body_invalid", "cmd_id and attempt start at 1")
            body = CommandBody(cmd_id, attempt, bytes(text))  # shown with '?' for bad bytes
        case MsgType.COMMAND_ACK:
            cmd_id, result = _COMMAND_ACK.unpack(plaintext)
            if result not in (CommandAckResult.ACCEPTED, CommandAckResult.DUPLICATE):
                raise Malformed("body_invalid", f"result {result}")
            if cmd_id == 0:
                raise Malformed("body_invalid", "cmd_id starts at 1")
            body = CommandAckBody(cmd_id, CommandAckResult(result))
    return body


def _check_fix(
    flags: StatusFlag, fix_time: int, lat_e7: int, lon_e7: int, *, carries_last_fix: bool
) -> None:
    """`STATUS` reports the current fix, so `FIX_VALID` is set exactly when `fix_time` is not 0.

    `SOS` and `MAN_DOWN` carry the last valid fix, which may be older than a fix that has since
    been lost, so there `FIX_VALID` (the current GNSS state) only implies `fix_time` is not 0.
    """
    fix_valid = bool(flags & StatusFlag.FIX_VALID)
    if carries_last_fix:
        consistent = not fix_valid or fix_time != 0
    else:
        consistent = fix_valid == (fix_time != 0)
    if not consistent:
        raise Malformed("body_invalid", "FIX_VALID does not match fix_time")
    if abs(lat_e7) > LAT_E7_LIMIT or abs(lon_e7) > LON_E7_LIMIT:
        raise Malformed("body_invalid", "coordinates out of range")


def decode_packet(packet: bytes, key: bytes, expected_net_id: int | None = None) -> Packet:
    """Steps 1, 2, 4, and 6 of the receive order, without the replay window (steps 3 and 5)."""
    header = parse_header(packet, expected_net_id)
    check_addressing(header)
    plaintext = decrypt_body(header, packet, key)
    return Packet(header, decode_body(header, plaintext))


def receive_uplink(packet: bytes, keys: dict[int, bytes], net_id: int) -> Packet:
    """Ingest's receive order without the replay window: steps 1, 2, 4, and 6.

    `keys` holds the enabled trackers only, so an unknown or disabled `src` fails step 2, as does
    any type that is not an uplink type. Steps 3 and 5 (the window) and 7 (logical IDs) wrap this.
    """
    header = parse_header(packet, expected_net_id=net_id)
    if header.type not in UPLINK_TYPES or header.src not in keys:
        raise Malformed("sender_or_direction", f"{header.type.name} from {header.src}")
    check_addressing(header)
    plaintext = decrypt_body(header, packet, keys[header.src])
    return Packet(header, decode_body(header, plaintext))
