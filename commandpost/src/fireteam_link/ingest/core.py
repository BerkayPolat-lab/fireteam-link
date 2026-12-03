"""Ingest's receive and downlink logic, free of I/O (decisions 0003, 0007 to 0011, 0014).

`Ingest` consumes serial bytes and bus requests and produces serial bytes, database rows, and
bus messages. It is synchronous and takes its clock as an argument, so tests drive it directly;
`fireteam_link.ingest.service` wires it to the serial port, the broker, and the event loop, and
runs every call on one worker thread that owns the write connection.

Uplink (spec section 3.4): structure, sender and direction, replay pre-check, decryption, window
update, body validation, then publish with the receive timestamp. Every rejection is counted,
logged, and stored in `rejections`, and never raises.

Downlink (spec section 10): a request is encoded only when it matches a committed record (the
urgent event exists, or the delivery is `pending` or `sent`), and its downlink counter is
committed before the frame reaches the gateway.
"""

import logging
import sqlite3
import statistics
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final, Literal

from fireteam_link.bus import Bus, Message, Payload
from fireteam_link.bus.topics import (
    DOWN_RESULT,
    NOTIFY_COMMIT,
    UP_COMMAND_ACK,
    UP_STATUS,
    UP_URGENT,
)
from fireteam_link.ingest.keystore import Keystore, sync_devices
from fireteam_link.protocol.constants import (
    ADDR_COMMAND_POST,
    FRAME_MAX_PAYLOAD,
    PI_PACKET_RETENTION_DAYS,
    PI_PURGE_BATCH_ROWS,
    RADIO_PROFILE_ID,
    RADIO_PROFILE_NAME,
    TRACKER_ID_MAX,
    TRACKER_ID_MIN,
    UPLINK_TYPES,
    FrameType,
    MsgType,
    TxStatus,
)
from fireteam_link.protocol.framing import (
    Frame,
    FrameDecoder,
    Heartbeat,
    Hello,
    PayloadError,
    RadioRx,
    RadioTx,
    TxResult,
    decode_log,
    encode_frame,
)
from fireteam_link.protocol.packet import (
    CommandAckBody,
    CommandBody,
    EventAckBody,
    Header,
    Malformed,
    StatusBody,
    UrgentBody,
    check_addressing,
    decode_body,
    decrypt_body,
    encode_packet,
    is_printable_ascii,
    parse_header,
)
from fireteam_link.protocol.replay import Replay, ReplayWindow
from fireteam_link.storage import record_change, transaction

log = logging.getLogger("fireteam_link.ingest")

COUNTER_MAX: Final = 0xFFFFFFFF
U64: Final = 1 << 64
# How long a RADIO_TX waits for its TX_RESULT before the attempt counts as failed. The gateway
# queues at most 8 frames of at most 113 ms airtime plus channel activity detection, so a
# healthy gateway always answers well inside this; it is a local choice, not a spec value.
TX_RESULT_TIMEOUT_MS: Final = 10_000
SKEW_SAMPLES: Final = 101
DAY_MS: Final = 86_400_000
# The gateway can miss a HELLO_REQ written the moment the USB port opens (seen on the bench with
# the WiFi LoRa 32 V4), so ingest repeats it until a HELLO arrives.
HELLO_RETRY_MS: Final = 2_000

Clock = Callable[[], int]
Send = Callable[[bytes], None]


def monotonic_ms() -> int:
    """For intervals: unlike the wall clock, it never jumps when the time is set."""
    return time.monotonic_ns() // 1_000_000


def msg_key(dev_id: int, key_ver: int, counter: int) -> str:
    return f"{dev_id}:{key_ver}:{counter}"


def _to_i64(value: int) -> int:
    return value - U64 if value >= 1 << 63 else value


def _to_u64(value: int) -> int:
    return value + U64 if value < 0 else value


@dataclass
class Inflight:
    """A RADIO_TX waiting for its TX_RESULT."""

    kind: Literal["event_ack", "command"]
    tx_ref: int
    packet: bytes
    counter: int
    request: Payload
    sent_at_ms: int


@dataclass
class IngestStats:
    accepted: Counter[str] = field(default_factory=Counter)  # by message type
    rejected: Counter[str] = field(default_factory=Counter)  # by reject reason
    downlinks_sent: Counter[str] = field(default_factory=Counter)
    downlinks_refused: Counter[str] = field(default_factory=Counter)
    frames_ignored_before_hello: int = 0
    hello_retries: int = 0
    gateway_restarts: int = 0


class Ingest:
    def __init__(
        self,
        db: sqlite3.Connection,
        keystore: Keystore,
        net_id: int,
        bus: Bus,
        send: Send,
        clock: Clock,
        monotonic: Clock = monotonic_ms,
        unsent: Callable[[], int] = lambda: 0,
    ) -> None:
        self.db = db
        self.keystore = keystore
        self.net_id = net_id
        self.bus = bus
        self._send = send
        self.clock = clock
        self._monotonic = monotonic
        self._unsent = unsent  # bytes written to the port that the gateway has not taken
        self.decoder = FrameDecoder()
        self.stats = IngestStats()
        self.gateway_ready = False  # a HELLO arrived on the current link
        self.link_open = False
        self._unsent_logged = False
        self._hello_req_at = 0
        self._link_hello_retries = 0
        self.boot_id: int | None = None
        self.inflight: dict[int, Inflight] = {}
        self._tx_seq = 0
        self._next_tx_ref = 1
        self._skews: deque[float] = deque(maxlen=SKEW_SAMPLES)
        with transaction(db):
            seqs = sync_devices(db, keystore, clock())
            self._set_gateway(connected=False, now=clock())
        self._hint(seqs)

    # Serial link ---------------------------------------------------------------------------

    def link_up(self) -> None:
        """The serial port (re)opened: ask the gateway to identify itself."""
        self.decoder = FrameDecoder()
        self.gateway_ready = False
        self.link_open = True
        self._link_hello_retries = 0
        self._unsent_logged = False
        self._send_hello_req()

    def request_hello(self) -> None:
        """Called periodically: repeats HELLO_REQ while the link is open and no HELLO has come."""
        if not self.link_open or self.gateway_ready:
            return
        if self._monotonic() - self._hello_req_at >= HELLO_RETRY_MS:
            if self._unsent():  # the gateway is not reading: one waiting request is enough
                if not self._unsent_logged:
                    self._unsent_logged = True
                    log.warning("the gateway is not reading its serial port; waiting for it")
                return
            self.stats.hello_retries += 1
            self._link_hello_retries += 1
            level = logging.INFO if self._link_hello_retries == 1 else logging.DEBUG
            log.log(level, "no HELLO from the gateway yet; sending HELLO_REQ again")
            self._send_hello_req()

    def _send_hello_req(self) -> None:
        self._hello_req_at = self._monotonic()
        self._write(FrameType.HELLO_REQ, b"")

    def link_down(self) -> None:
        """The serial port closed: partial frames are lost and pending attempts fail."""
        self.decoder = FrameDecoder()
        self.gateway_ready = False
        self.link_open = False
        now = self.clock()
        for ref in list(self.inflight):
            self._finish(self.inflight.pop(ref), None, now)
        with transaction(self.db):
            seq = self._set_gateway(connected=False, now=now)
        self._hint([seq] if seq else [])

    def feed(self, data: bytes) -> None:
        """Bytes from the serial port, in arrival order. The receive time is stamped here."""
        for frame in self.decoder.feed(data):
            self.on_frame(frame, self.clock())

    def on_frame(self, frame: Frame, received_at_ms: int) -> None:
        if frame.type is FrameType.HELLO:
            self._on_hello(frame, received_at_ms)
            return
        if not self.gateway_ready:
            # ROM and bootloader output cannot be hooked into LOG frames (spec 6.3).
            self.stats.frames_ignored_before_hello += 1
            return
        try:
            match frame.type:
                case FrameType.RADIO_RX:
                    self.on_radio_rx(RadioRx.decode(frame.payload), received_at_ms)
                case FrameType.TX_RESULT:
                    self._on_tx_result(TxResult.decode(frame.payload), received_at_ms)
                case FrameType.HEARTBEAT:
                    self._on_heartbeat(Heartbeat.decode(frame.payload), received_at_ms)
                case FrameType.LOG:
                    log.info("gateway: %s", decode_log(frame.payload).rstrip())
                case _:
                    log.warning("ignoring %s from the gateway", frame.type.name)
        except PayloadError as exc:
            log.warning("malformed %s payload: %s", frame.type.name, exc)

    def _write(self, frame_type: FrameType, payload: bytes) -> None:
        frame = encode_frame(frame_type, self._tx_seq, payload)
        self._tx_seq = (self._tx_seq + 1) & 0xFF
        self._send(frame)

    # Gateway status ------------------------------------------------------------------------

    def _on_hello(self, frame: Frame, now: int) -> None:
        try:
            hello = Hello.decode(frame.payload)
        except PayloadError as exc:
            log.warning("malformed HELLO: %s", exc)
            return
        restarted = self.boot_id is not None and hello.boot_id != self.boot_id
        repeated = self.gateway_ready and not restarted  # it answered a retried HELLO_REQ twice
        self.boot_id = hello.boot_id
        self.gateway_ready = True
        if hello.radio_profile_id != RADIO_PROFILE_ID:
            log.error(
                "gateway runs radio profile %d, expected %d (%s)",
                hello.radio_profile_id,
                RADIO_PROFILE_ID,
                RADIO_PROFILE_NAME,
            )
        firmware = f"{hello.fw_major}.{hello.fw_minor}.{hello.fw_patch}"
        with transaction(self.db):
            self.db.execute(
                "UPDATE gateway_status SET boot_id = ?, firmware = ?, radio_profile_id = ?, "
                "hello_at_ms = ?, updated_at_ms = ? WHERE id = 1",
                (hello.boot_id, firmware, hello.radio_profile_id, now, now),
            )
            seq = self._set_gateway(connected=True, now=now, force=not repeated)
        self._hint([seq] if seq else [])
        log.log(
            logging.DEBUG if repeated else logging.INFO,
            "gateway %s boot_id %08x profile %d",
            firmware,
            hello.boot_id,
            hello.radio_profile_id,
        )
        if restarted:
            # The gateway lost its queue; resend the same bytes (same counter and nonce, so
            # a copy that did go out is only dropped as a duplicate by the tracker).
            self.stats.gateway_restarts += 1
            for pending in self.inflight.values():
                pending.sent_at_ms = now
                self._write(FrameType.RADIO_TX, RadioTx(pending.tx_ref, pending.packet).encode())

    def _on_heartbeat(self, hb: Heartbeat, now: int) -> None:
        with transaction(self.db):
            self.db.execute(
                "UPDATE gateway_status SET heartbeat_at_ms = ?, rx_ok = ?, rx_crc_errors = ?, "
                "tx_ok = ?, tx_failed = ?, serial_errors = ?, queue_depth = ?, "
                "updated_at_ms = ? WHERE id = 1",
                (
                    now,
                    hb.rx_ok,
                    hb.rx_crc_errors,
                    hb.tx_ok,
                    hb.tx_failed,
                    hb.serial_errors,
                    hb.queue_depth,
                    now,
                ),
            )

    def _set_gateway(self, *, connected: bool, now: int, force: bool = False) -> int | None:
        """Updates the single gateway row; returns a change seq when the API view changed."""
        row = self.db.execute(
            "SELECT connected, radio_profile_id FROM gateway_status WHERE id = 1"
        ).fetchone()
        if row is None:
            self.db.execute(
                "INSERT INTO gateway_status (id, connected, updated_at_ms) VALUES (1, ?, ?)",
                (int(connected), now),
            )
            profile_id = None
        else:
            if bool(row["connected"]) == connected and not force:
                return None
            self.db.execute(
                "UPDATE gateway_status SET connected = ?, updated_at_ms = ? WHERE id = 1",
                (int(connected), now),
            )
            profile_id = row["radio_profile_id"]
        if force:
            profile_id = self.db.execute(
                "SELECT radio_profile_id FROM gateway_status WHERE id = 1"
            ).fetchone()[0]
        view = {
            "connected": connected,
            "radio_profile": RADIO_PROFILE_NAME
            if connected and profile_id == RADIO_PROFILE_ID
            else None,
        }
        return record_change(self.db, "gateway", "gateway", "upsert", view, now)

    # Uplink --------------------------------------------------------------------------------

    def on_radio_rx(self, rx: RadioRx, received_at_ms: int) -> None:
        """Steps 1 to 7 of spec section 3.4 for one received LoRa packet."""
        packet = rx.packet
        try:
            header = parse_header(packet, expected_net_id=self.net_id)  # step 1
            entry = self.keystore.enabled(header.src)
            if header.type not in UPLINK_TYPES or entry is None:  # step 2
                raise Malformed("sender_or_direction", f"{header.type.name} from {header.src}")
            check_addressing(header)
        except Malformed as exc:
            self._reject(exc.reason, packet, rx, received_at_ms, str(exc))
            return

        key_ver = entry.key_ver
        window = self._uplink_window(header.src, key_ver)
        verdict = window.check(header.counter)  # step 3, no state change
        if verdict is not Replay.NEW:
            self._reject(verdict.value, packet, rx, received_at_ms)
            return
        try:
            plaintext = decrypt_body(header, packet, entry.aes_key)  # step 4
        except Malformed as exc:
            self._reject(exc.reason, packet, rx, received_at_ms)
            return

        window.accept(header.counter)  # step 5
        body_error: Malformed | None = None
        try:
            body = decode_body(header, plaintext)  # step 6
        except Malformed as exc:
            body_error = exc
        key = msg_key(header.src, key_ver, header.counter)
        with transaction(self.db):
            self._store_uplink_window(header.src, key_ver, window, received_at_ms)
            if body_error is None:
                self.db.execute(
                    "INSERT INTO packets (msg_key, dev_id, key_ver, counter, type, "
                    "received_at_ms, rssi_dbm_x10, snr_db_x4, freq_err_hz, gw_uptime_ms, "
                    "hop_count, last_hop) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        key,
                        header.src,
                        key_ver,
                        header.counter,
                        header.type.name,
                        received_at_ms,
                        rx.rssi_dbm_x10,
                        rx.snr_db_x4,
                        rx.freq_err_hz,
                        rx.gw_uptime_ms,
                        header.hop_count,
                        header.last_hop,
                    ),
                )
            else:
                self._insert_rejection("body_invalid", packet, rx, received_at_ms)
        if body_error is not None:
            self._count_reject("body_invalid", header.src, str(body_error))
            return

        self.stats.accepted[header.type.name] += 1
        self._publish_uplink(header, key_ver, key, body, rx, received_at_ms)  # step 7

    def _publish_uplink(
        self,
        header: Header,
        key_ver: int,
        key: str,
        body: object,
        rx: RadioRx,
        received_at_ms: int,
    ) -> None:
        common: Payload = {
            "msg_key": key,
            "dev_id": header.src,
            "key_ver": key_ver,
            "counter": header.counter,
            "type": header.type.name,
            "received_at_ms": received_at_ms,
            "link": {
                "rssi_dbm_x10": rx.rssi_dbm_x10,
                "snr_db_x4": rx.snr_db_x4,
                "hop_count": header.hop_count,
                "last_hop": header.last_hop,
                "trusted": False,
            },
        }
        if isinstance(body, StatusBody):
            self._note_skew(body.fix_time, received_at_ms)
            payload = {
                "schema": UP_STATUS.schema,
                **common,
                "body": {
                    "fix_time": body.fix_time,
                    "lat_e7": body.lat_e7,
                    "lon_e7": body.lon_e7,
                    "speed_cms": body.speed_cms,
                    "hdop_x10": body.hdop_x10,
                    "sats": body.sats,
                    "battery_mv": body.battery_mv,
                    "flags": int(body.flags),
                },
            }
            self.bus.publish(UP_STATUS, payload, dev=header.src)
        elif isinstance(body, UrgentBody):
            payload = {
                "schema": UP_URGENT.schema,
                **common,
                "body": {
                    "event_id": body.event_id,
                    "attempt": body.attempt,
                    "fix_time": body.fix_time,
                    "lat_e7": body.lat_e7,
                    "lon_e7": body.lon_e7,
                    "flags": int(body.flags),
                },
            }
            self.bus.publish(UP_URGENT, payload, dev=header.src)
        elif isinstance(body, CommandAckBody):
            payload = {
                "schema": UP_COMMAND_ACK.schema,
                **common,
                "body": {"cmd_id": body.cmd_id, "result": int(body.result)},
            }
            self.bus.publish(UP_COMMAND_ACK, payload, dev=header.src)
        else:  # pragma: no cover - parse_header and the uplink check exclude downlink types
            raise AssertionError(type(body))

    def _reject(
        self, reason: str, packet: bytes, rx: RadioRx, received_at_ms: int, detail: str = ""
    ) -> None:
        with transaction(self.db):
            self._insert_rejection(reason, packet, rx, received_at_ms)
        self._count_reject(reason, packet[2] if len(packet) > 2 else None, detail)

    def _count_reject(self, reason: str, src: int | None, detail: str) -> None:
        self.stats.rejected[reason] += 1
        log.info("rejected packet from %s: %s", src, detail or reason)

    def _insert_rejection(
        self, reason: str, packet: bytes, rx: RadioRx, received_at_ms: int
    ) -> None:
        self.db.execute(
            "INSERT INTO rejections (received_at_ms, reason, claimed_src, counter, length, "
            "rssi_dbm_x10, snr_db_x4) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                received_at_ms,
                reason,
                packet[2] if len(packet) > 2 else None,
                int.from_bytes(packet[4:8], "little") if len(packet) >= 8 else None,
                min(len(packet), 255),
                rx.rssi_dbm_x10,
                rx.snr_db_x4,
            ),
        )

    def _link_row(self, dev_id: int, key_ver: int) -> sqlite3.Row | None:
        row: sqlite3.Row | None = self.db.execute(
            "SELECT * FROM device_link_state WHERE dev_id = ? AND key_ver = ?",
            (dev_id, key_ver),
        ).fetchone()
        return row

    def _uplink_window(self, dev_id: int, key_ver: int) -> ReplayWindow:
        row = self._link_row(dev_id, key_ver)
        if row is None:
            return ReplayWindow()
        return ReplayWindow(int(row["uplink_highest"]), _to_u64(int(row["uplink_bitmap"])))

    def _store_uplink_window(
        self, dev_id: int, key_ver: int, window: ReplayWindow, now: int
    ) -> None:
        self.db.execute(
            "INSERT INTO device_link_state (dev_id, key_ver, uplink_highest, uplink_bitmap, "
            "updated_at_ms) VALUES (?, ?, ?, ?, ?) ON CONFLICT (dev_id, key_ver) DO UPDATE SET "
            "uplink_highest = excluded.uplink_highest, uplink_bitmap = excluded.uplink_bitmap, "
            "updated_at_ms = excluded.updated_at_ms",
            (dev_id, key_ver, window.highest, _to_i64(window.seen), now),
        )

    def _note_skew(self, fix_time: int, received_at_ms: int) -> None:
        if fix_time:
            self._skews.append(received_at_ms / 1000 - fix_time)

    def clock_skew_s(self) -> float | None:
        """Median of receive time minus `fix_time` over recent fixes (decision 0017)."""
        return statistics.median(self._skews) if self._skews else None

    # Downlink ------------------------------------------------------------------------------

    def on_event_ack_request(self, message: Message) -> None:
        """`fl/v1/down/event-ack/{dev}`: send `EVENT_ACK` for a recorded urgent event."""
        p = message.payload
        try:
            dev_id, key_ver = int(p["dev_id"]), int(p["key_ver"])
            event_id, event_type = int(p["event_id"]), MsgType[str(p["event_type"])]
        except (KeyError, ValueError, TypeError):
            self._refuse("event_ack", "malformed request", p)
            return
        reason = self._check_target(dev_id, key_ver, message.topic)
        if reason is None and event_type not in (MsgType.SOS, MsgType.MAN_DOWN):
            reason = "event_type is not SOS or MAN_DOWN"
        if reason is None and not 1 <= event_id <= 0xFFFF:
            reason = "event_id out of range"
        if reason is None:
            row = self.db.execute(
                "SELECT 1 FROM urgent_events WHERE dev_id = ? AND key_ver = ? AND event_id = ? "
                "AND event_type = ?",
                (dev_id, key_ver, event_id, event_type.name),
            ).fetchone()
            if row is None:
                reason = "no recorded urgent event"
        if reason is not None:
            self._refuse("event_ack", reason, p)
            return
        if not self.gateway_ready:
            # Nothing tracks acknowledgment deliveries; the tracker's next retry asks again.
            log.info("gateway offline, dropping EVENT_ACK for %s", p.get("msg_key"))
            return
        sent = self._send_downlink(
            "event_ack", dev_id, key_ver, MsgType.EVENT_ACK, EventAckBody(event_id, event_type), p
        )
        if sent is None:
            log.warning("EVENT_ACK for %s not sent: downlink counter exhausted", p.get("msg_key"))

    def on_command_request(self, message: Message) -> None:
        """`fl/v1/down/command/{dev}`: send one attempt of a `COMMAND` for a live delivery."""
        p = message.payload
        try:
            dev_id, key_ver, cmd_id = int(p["dev_id"]), int(p["key_ver"]), int(p["cmd_id"])
            delivery_id, attempt = int(p["delivery_id"]), int(p["attempt"])
            text = str(p["text"])
        except (KeyError, ValueError, TypeError):
            self._refuse("command", "malformed request", p)
            return
        reason = self._check_target(dev_id, key_ver, message.topic)
        raw = text.encode("ascii", errors="replace")
        if reason is None and not (1 <= len(raw) <= 48 and is_printable_ascii(raw)):
            reason = "text is not 1 to 48 printable ASCII characters"
        if reason is None and not (1 <= cmd_id <= 0xFFFF and 1 <= attempt <= 8):
            reason = "cmd_id or attempt out of range"
        if reason is None:
            row = self.db.execute(
                "SELECT d.status, m.text FROM deliveries d JOIN messages m USING (message_id) "
                "WHERE d.delivery_id = ? AND d.dev_id = ? AND d.key_ver = ? AND d.cmd_id = ?",
                (delivery_id, dev_id, key_ver, cmd_id),
            ).fetchone()
            if row is None:
                reason = "no matching delivery"
            elif row["status"] not in ("pending", "sent"):
                reason = f"delivery is {row['status']}"
            elif row["text"] != text:
                reason = "text differs from the committed message"
        if reason is not None:
            self._refuse("command", reason, p)
            self._publish_result(p, "refused", None, None, None, self.clock())
            return
        if not self.gateway_ready:
            self._publish_result(p, "failed", None, None, None, self.clock())
            return
        sent = self._send_downlink(
            "command",
            dev_id,
            key_ver,
            MsgType.COMMAND,
            CommandBody(cmd_id, min(attempt, 255), raw),
            p,
        )
        if sent is None:
            self._publish_result(p, "failed", None, None, None, self.clock())

    def _check_target(self, dev_id: int, key_ver: int, topic: str) -> str | None:
        if not TRACKER_ID_MIN <= dev_id <= TRACKER_ID_MAX:
            return "dev_id is not a tracker"
        if topic.rsplit("/", 1)[-1] != str(dev_id):
            return "topic and dev_id disagree"
        entry = self.keystore.enabled(dev_id)
        if entry is None:
            return "unknown or disabled device"
        if entry.key_ver != key_ver:
            return f"key_ver {key_ver} is not the provisioned {entry.key_ver}"
        return None

    def _refuse(self, kind: str, reason: str, payload: Payload) -> None:
        self.stats.downlinks_refused[kind] += 1
        log.warning("refused %s request %s: %s", kind, payload.get("request_id"), reason)

    def _send_downlink(
        self,
        kind: Literal["event_ack", "command"],
        dev_id: int,
        key_ver: int,
        msg_type: MsgType,
        body: EventAckBody | CommandBody,
        request: Payload,
    ) -> Inflight | None:
        entry = self.keystore.enabled(dev_id)
        assert entry is not None
        now = self.clock()
        with transaction(self.db):
            counter = self._take_downlink_counter(dev_id, key_ver, now)
        if counter is None:
            return None
        header = Header(msg_type, self.net_id, ADDR_COMMAND_POST, dev_id, counter)
        packet = encode_packet(header, body, entry.aes_key)
        tx_ref = self._allocate_tx_ref()
        pending = Inflight(kind, tx_ref, packet, counter, request, now)
        self.inflight[tx_ref] = pending
        payload = RadioTx(tx_ref, packet).encode()
        assert len(payload) <= FRAME_MAX_PAYLOAD
        self._write(FrameType.RADIO_TX, payload)
        self.stats.downlinks_sent[kind] += 1
        return pending

    def _take_downlink_counter(self, dev_id: int, key_ver: int, now: int) -> int | None:
        """Takes the next downlink counter and marks it used, inside the caller's transaction.

        The transaction commits before the frame is written, with `synchronous = FULL`, so a
        power cut can never put the same counter (and nonce) on air twice (decision 0008).
        """
        row = self._link_row(dev_id, key_ver)
        if row is None:
            self.db.execute(
                "INSERT INTO device_link_state (dev_id, key_ver, updated_at_ms) VALUES (?, ?, ?)",
                (dev_id, key_ver, now),
            )
            row = self._link_row(dev_id, key_ver)
            assert row is not None
        counter = int(row["downlink_next"])
        if counter > COUNTER_MAX:
            return None
        used = ReplayWindow(int(row["downlink_highest"]), _to_u64(int(row["downlink_bitmap"])))
        used.accept(counter)
        self.db.execute(
            "UPDATE device_link_state SET downlink_next = ?, downlink_highest = ?, "
            "downlink_bitmap = ?, updated_at_ms = ? WHERE dev_id = ? AND key_ver = ?",
            (counter + 1, used.highest, _to_i64(used.seen), now, dev_id, key_ver),
        )
        return counter

    def _allocate_tx_ref(self) -> int:
        for _ in range(0x10000):
            ref = self._next_tx_ref
            self._next_tx_ref = ref % 0xFFFF + 1
            if ref not in self.inflight:
                return ref
        raise RuntimeError("no free tx_ref")  # pragma: no cover - at most 8 are ever queued

    def _on_tx_result(self, result: TxResult, now: int) -> None:
        pending = self.inflight.pop(result.tx_ref, None)
        if pending is None:
            log.warning("TX_RESULT for unknown tx_ref %d", result.tx_ref)
            return
        self._finish(pending, result, now)

    def _finish(self, pending: Inflight, result: TxResult | None, now: int) -> None:
        status = None if result is None else result.status
        if pending.kind == "event_ack":
            # Spec section 10: logged only; a tracker that misses it retries the event.
            log.info(
                "EVENT_ACK for %s: %s",
                pending.request.get("msg_key"),
                "no TX_RESULT" if status is None else status.name,
            )
            return
        outcome = "sent" if status is TxStatus.OK else "failed"
        self._publish_result(
            pending.request,
            outcome,
            pending.counter,
            None if result is None else int(result.status),
            None if result is None else result.airtime_ms,
            now,
        )

    def _publish_result(
        self,
        request: Payload,
        outcome: str,
        counter: int | None,
        tx_status: int | None,
        airtime_ms: int | None,
        now: int,
    ) -> None:
        fields = ("request_id", "delivery_id", "attempt", "dev_id", "key_ver", "cmd_id")
        if not all(k in request for k in fields):
            return  # a malformed request has nothing to answer
        payload: Payload = {
            "schema": DOWN_RESULT.schema,
            **{k: request[k] for k in fields},
            "outcome": outcome,
            "counter": counter,
            "tx_status": tx_status,
            "airtime_ms": airtime_ms,
            "completed_at_ms": now,
        }
        self.bus.publish(DOWN_RESULT, payload, dev=request["dev_id"])

    def expire_inflight(self) -> None:
        """Fails attempts whose TX_RESULT never came (call periodically)."""
        now = self.clock()
        for ref, pending in list(self.inflight.items()):
            if now - pending.sent_at_ms >= TX_RESULT_TIMEOUT_MS:
                del self.inflight[ref]
                self._finish(pending, None, now)

    # Housekeeping --------------------------------------------------------------------------

    def purge(self) -> int:
        """Deletes packets and rejections older than the retention period, in batches."""
        cutoff = self.clock() - PI_PACKET_RETENTION_DAYS * DAY_MS
        removed = 0
        for table, key in (("packets", "packet_id"), ("rejections", "rejection_id")):
            while True:
                with transaction(self.db):
                    n = self.db.execute(
                        f"DELETE FROM {table} WHERE {key} IN (SELECT {key} FROM {table} "
                        "WHERE received_at_ms < ? LIMIT ?)",
                        (cutoff, PI_PURGE_BATCH_ROWS),
                    ).rowcount
                removed += n
                if n < PI_PURGE_BATCH_ROWS:
                    break
        return removed

    def _hint(self, seqs: list[int]) -> None:
        if seqs:
            payload = {"schema": NOTIFY_COMMIT.schema, "service": "ingest", "seq": max(seqs)}
            self.bus.publish(NOTIFY_COMMIT, payload)
