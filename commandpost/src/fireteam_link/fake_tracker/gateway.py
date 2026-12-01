"""A simulated gateway speaking the serial framing of spec section 6."""

import contextlib
import random
from dataclasses import dataclass, field

from fireteam_link.fake_tracker.tracker import FakeTracker
from fireteam_link.protocol.constants import RADIO_PROFILE_ID, FrameType, TxStatus
from fireteam_link.protocol.framing import (
    FrameDecoder,
    Heartbeat,
    Hello,
    RadioRx,
    RadioTx,
    TxResult,
    encode_frame,
)
from fireteam_link.protocol.packet import Malformed
from fireteam_link.protocol.relay import relayed_copy


@dataclass
class GatewayConfig:
    boot_id: int = 0xA1B2C3D4
    firmware: tuple[int, int, int] = (1, 0, 0)
    radio_profile_id: int = RADIO_PROFILE_ID
    rssi_dbm_x10: int = -874
    snr_db_x4: int = 29
    freq_err_hz: int = -1150
    airtime_ms: int = 57
    tx_status: TxStatus = TxStatus.OK
    downlink_loss: float = 0.0  # chance a transmitted downlink never reaches the tracker
    answer_tx: bool = True  # False: swallow RADIO_TX without a TX_RESULT
    seed: int = 1


@dataclass
class FakeGateway:
    """Turns tracker packets into serial bytes for ingest, and ingest's bytes into downlinks.

    `relays` maps a tracker to the relay that carries its traffic both ways, so its packets
    arrive with `hop_count` 1 and `last_hop` set to the relay, as on air.
    """

    config: GatewayConfig = field(default_factory=GatewayConfig)
    trackers: dict[int, FakeTracker] = field(default_factory=dict)
    relays: dict[int, int] = field(default_factory=dict)
    uptime_ms: int = 0
    received_tx: list[RadioTx] = field(default_factory=list)
    replies: list[bytes] = field(default_factory=list)  # tracker uplinks caused by downlinks
    hello_requests: int = 0
    _seq: int = 0
    _decoder: FrameDecoder = field(default_factory=FrameDecoder)
    _rng: random.Random = field(init=False)
    _rx_ok: int = 0
    _tx_ok: int = 0
    _tx_failed: int = 0

    def __post_init__(self) -> None:
        self._rng = random.Random(self.config.seed)

    def add(self, tracker: FakeTracker, via_relay: int | None = None) -> FakeTracker:
        self.trackers[tracker.dev_id] = tracker
        if via_relay is not None:
            self.relays[tracker.dev_id] = via_relay
        return tracker

    def _frame(self, frame_type: FrameType, payload: bytes) -> bytes:
        frame = encode_frame(frame_type, self._seq, payload)
        self._seq = (self._seq + 1) & 0xFF
        return frame

    # Gateway to Pi -------------------------------------------------------------------------

    def hello(self) -> bytes:
        c = self.config
        return self._frame(
            FrameType.HELLO, Hello(c.boot_id, *c.firmware, c.radio_profile_id).encode()
        )

    def restart(self, boot_id: int) -> bytes:
        """A gateway reboot: a new boot ID, a fresh decoder, and a HELLO."""
        self.config.boot_id = boot_id
        self._decoder = FrameDecoder()
        self.uptime_ms = 0
        return self.hello()

    def heartbeat(self) -> bytes:
        hb = Heartbeat(self._rx_ok, 0, self._tx_ok, self._tx_failed, 0, 0)
        return self._frame(FrameType.HEARTBEAT, hb.encode())

    def log(self, text: str) -> bytes:
        return self._frame(FrameType.LOG, text.encode())

    def uplink(self, packet: bytes, *, relayed_by: int | None = None) -> bytes:
        """A `RADIO_RX` frame for a packet heard on air."""
        src = packet[2] if len(packet) > 2 else 0
        relay = relayed_by if relayed_by is not None else self.relays.get(src)
        if relay is not None:
            # A relay drops what fails its header checks; such a packet is heard directly.
            with contextlib.suppress(Malformed):
                packet = relayed_copy(packet, relay)
        self._rx_ok += 1
        c = self.config
        rx = RadioRx(c.rssi_dbm_x10, c.snr_db_x4, c.freq_err_hz, self.uptime_ms, packet)
        return self._frame(FrameType.RADIO_RX, rx.encode())

    # Pi to gateway -------------------------------------------------------------------------

    def feed(self, data: bytes) -> bytes:
        """Bytes written by ingest; returns the gateway's answers (`TX_RESULT`, `HELLO`)."""
        out = bytearray()
        for frame in self._decoder.feed(data):
            if frame.type is FrameType.HELLO_REQ:
                self.hello_requests += 1
                out += self.hello()
            elif frame.type is FrameType.RADIO_TX:
                out += self._transmit(RadioTx.decode(frame.payload))
        return bytes(out)

    def _transmit(self, tx: RadioTx) -> bytes:
        self.received_tx.append(tx)
        c = self.config
        if not c.answer_tx:
            return b""
        if c.tx_status is TxStatus.OK:
            self._tx_ok += 1
            self._deliver(tx.packet)
        else:
            self._tx_failed += 1
        return self._frame(
            FrameType.TX_RESULT, TxResult(tx.tx_ref, c.tx_status, c.airtime_ms).encode()
        )

    def _deliver(self, packet: bytes) -> None:
        dst = packet[3] if len(packet) > 3 else None
        tracker = self.trackers.get(dst) if dst is not None else None
        if tracker is None or self._rng.random() < self.config.downlink_loss:
            return
        relay = self.relays.get(tracker.dev_id)
        if relay is not None:
            packet = relayed_copy(packet, relay)
        reply = tracker.receive(packet)
        if reply is not None:
            self.replies.append(reply)

    def take_replies(self) -> list[bytes]:
        replies, self.replies = self.replies, []
        return replies
