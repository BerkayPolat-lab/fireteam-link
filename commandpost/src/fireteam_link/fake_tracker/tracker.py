"""A simulated tracker: uplink encoding and the receive side of spec sections 3.4 and 9.2."""

from dataclasses import dataclass, field

from fireteam_link.protocol.constants import (
    ADDR_COMMAND_POST,
    DOWNLINK_TYPES,
    CommandAckResult,
    MsgType,
    StatusFlag,
)
from fireteam_link.protocol.counters import advance_event_id
from fireteam_link.protocol.ids import TrackerCommandWindow
from fireteam_link.protocol.packet import (
    CommandAckBody,
    CommandBody,
    EventAckBody,
    Header,
    Malformed,
    StatusBody,
    UrgentBody,
    decode_body,
    decrypt_body,
    encode_packet,
    parse_header,
)
from fireteam_link.protocol.replay import Replay, ReplayWindow
from fireteam_link.protocol.vectors import NET_ID, test_key


@dataclass(frozen=True)
class Fix:
    fix_time: int  # GNSS UTC seconds
    lat_e7: int
    lon_e7: int
    speed_cms: int = 0
    hdop_x10: int = 9
    sats: int = 10


@dataclass
class ActiveEvent:
    event_type: MsgType
    event_id: int
    attempt: int = 0
    acked: bool = False


@dataclass
class FakeTracker:
    """One tracker's identity and protocol state.

    Every method that transmits returns the encoded packet; the caller decides whether it
    reaches the gateway (directly, through a relay, or not at all).
    """

    dev_id: int
    key_ver: int = 1
    key: bytes = b""
    net_id: int = NET_ID
    counter: int = 1
    next_event_id: int = 1
    battery_mv: int = 3900
    no_fix_hdop_x10: int = 0xFF  # spec section 2: 0xFF is unknown; 0 is also legal
    flags: StatusFlag = field(default_factory=lambda: StatusFlag(0))
    last_fix: Fix | None = None
    downlink_window: ReplayWindow = field(default_factory=ReplayWindow)
    commands: TrackerCommandWindow = field(default_factory=TrackerCommandWindow)
    events: dict[MsgType, ActiveEvent] = field(default_factory=dict)
    messages: list[str] = field(default_factory=list)  # shown to the wearer, newest last
    rejected: list[str] = field(default_factory=list)  # reasons for dropped downlinks

    def __post_init__(self) -> None:
        if not self.key:
            self.key = test_key(self.dev_id)

    # Uplink --------------------------------------------------------------------------------

    def _take_counter(self) -> int:
        value = self.counter
        self.counter += 1
        return value

    def _header(self, msg_type: MsgType) -> Header:
        return Header(
            msg_type,
            self.net_id,
            self.dev_id,
            ADDR_COMMAND_POST,
            self._take_counter(),
            last_hop=self.dev_id,
        )

    def status(self, fix: Fix | None = None, *, moving: bool = False) -> bytes:
        flags = self.flags & ~(StatusFlag.FIX_VALID | StatusFlag.MOVING)
        if moving:
            flags |= StatusFlag.MOVING
        if fix is not None:
            flags |= StatusFlag.FIX_VALID
            self.last_fix = fix
            body = StatusBody(
                fix.fix_time,
                fix.lat_e7,
                fix.lon_e7,
                fix.speed_cms,
                fix.hdop_x10,
                fix.sats,
                self.battery_mv,
                flags,
            )
        else:
            body = StatusBody(0, 0, 0, 0, self.no_fix_hdop_x10, 0, self.battery_mv, flags)
        self.flags = flags
        return encode_packet(self._header(MsgType.STATUS), body, self.key)

    def start_event(self, event_type: MsgType) -> int:
        """S1 or M11: takes an event ID, sets the flag, and returns the ID."""
        if event_type not in (MsgType.SOS, MsgType.MAN_DOWN):
            raise ValueError("only SOS and MAN_DOWN are events")
        event_id = self.next_event_id
        self.next_event_id = advance_event_id(event_id, 1)
        self.events[event_type] = ActiveEvent(event_type, event_id)
        self.flags |= (
            StatusFlag.SOS_ACTIVE if event_type is MsgType.SOS else StatusFlag.MAN_DOWN_ACTIVE
        )
        return event_id

    def urgent_attempt(self, event_type: MsgType) -> bytes:
        """The next attempt of the active event, with a new counter (S3, M12)."""
        event = self.events[event_type]
        event.attempt = min(event.attempt + 1, 255)
        fix = self.last_fix or Fix(0, 0, 0)
        body = UrgentBody(
            event.event_id, event.attempt, fix.fix_time, fix.lat_e7, fix.lon_e7, self.flags
        )
        return encode_packet(self._header(event_type), body, self.key)

    def sos(self) -> bytes:
        self.start_event(MsgType.SOS)
        return self.urgent_attempt(MsgType.SOS)

    def man_down(self) -> bytes:
        self.start_event(MsgType.MAN_DOWN)
        return self.urgent_attempt(MsgType.MAN_DOWN)

    def clear(self, event_type: MsgType) -> None:
        """S6 or M15: the wearer clears the alarm."""
        self.events.pop(event_type, None)
        self.flags &= ~(
            StatusFlag.SOS_ACTIVE if event_type is MsgType.SOS else StatusFlag.MAN_DOWN_ACTIVE
        )

    def command_ack(self, cmd_id: int, result: CommandAckResult) -> bytes:
        return encode_packet(
            self._header(MsgType.COMMAND_ACK), CommandAckBody(cmd_id, result), self.key
        )

    # Downlink ------------------------------------------------------------------------------

    def receive(self, packet: bytes) -> bytes | None:
        """Handles a downlink addressed to this tracker; returns a `COMMAND_ACK` to send, if any.

        Follows the tracker side of spec section 3.4: structure, addressing, replay window,
        tag, then body. Rejections are recorded in `rejected` and never raise.
        """
        try:
            header = parse_header(packet, expected_net_id=self.net_id)
            if (
                header.type not in DOWNLINK_TYPES
                or header.src != ADDR_COMMAND_POST
                or header.dst != self.dev_id
            ):
                raise Malformed("sender_or_direction")
            verdict = self.downlink_window.check(header.counter)
            if verdict is not Replay.NEW:
                self.rejected.append(verdict.value)
                return None
            plaintext = decrypt_body(header, packet, self.key)
            self.downlink_window.accept(header.counter)
            body = decode_body(header, plaintext)
        except Malformed as exc:
            self.rejected.append(exc.reason)
            return None
        if isinstance(body, EventAckBody):
            event = self.events.get(body.event_type)
            if event is not None and event.event_id == body.event_id:
                event.acked = True  # S4 / M13: retries stop, the flag stays set
            return None
        assert isinstance(body, CommandBody)
        outcome = self.commands.receive(body.cmd_id)
        if outcome.show:
            self.messages.append(body.display_text())
        return self.command_ack(body.cmd_id, outcome.result)

    def acked(self, event_type: MsgType) -> bool:
        event = self.events.get(event_type)
        return event is not None and event.acked
