"""Serial framing between the gateway and the Pi (decision 0003).

On the wire: COBS(frame_type u8 | seq u8 | payload 0..255 | crc16 LE) followed by 0x00.
The CRC is CRC-16/CCITT-FALSE (polynomial 0x1021, initial value 0xFFFF) over type, seq, and
payload. The decoder resynchronizes at every 0x00, so corruption costs at most one frame.
"""

import binascii
import struct
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Final

from fireteam_link.protocol.constants import (
    FRAME_CRC_INIT,
    FRAME_MAX_ENCODED,
    FRAME_MAX_PAYLOAD,
    FrameType,
    TxStatus,
)

DELIMITER: Final = 0x00
_RAW_MIN: Final = 4  # type, seq, crc16


def crc16_ccitt_false(data: bytes) -> int:
    return binascii.crc_hqx(data, FRAME_CRC_INIT)


def cobs_encode(data: bytes) -> bytes:
    """Consistent Overhead Byte Stuffing in its canonical form; the output contains no 0x00.

    A run of 254 non-zero bytes that ends the data gets no trailing 0x01 code byte, matching the
    reference C encoder, so C and Python produce byte-identical frames.
    """
    out = bytearray((0,))
    code_index = 0
    code = 1
    for i, byte in enumerate(data):
        if byte:
            out.append(byte)
            code += 1
        if not byte or code == 0xFF:
            out[code_index] = code
            code = 1
            code_index = len(out)
            if not byte or i < len(data) - 1:
                out.append(0)
    if code_index < len(out):
        out[code_index] = code
    return bytes(out)


class CobsError(ValueError):
    pass


def cobs_decode(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        code = data[i]
        if code == 0:
            raise CobsError("zero byte inside a frame")
        end = i + code
        if end > len(data):
            raise CobsError("code runs past the end of the frame")
        block = data[i + 1 : end]
        if 0 in block:
            raise CobsError("zero byte inside a frame")
        out += block
        i = end
        if code != 255 and i < len(data):
            out.append(0)
    return bytes(out)


def encode_frame(frame_type: int, seq: int, payload: bytes) -> bytes:
    """Returns the encoded frame including the trailing 0x00 delimiter."""
    if len(payload) > FRAME_MAX_PAYLOAD:
        raise ValueError("payload longer than 255 bytes")
    if not 0 <= frame_type <= 0xFF or not 0 <= seq <= 0xFF:
        raise ValueError("frame_type and seq are single bytes")
    raw = bytes((frame_type, seq)) + payload
    raw += crc16_ccitt_false(raw).to_bytes(2, "little")
    encoded = cobs_encode(raw) + bytes((DELIMITER,))
    assert len(encoded) <= FRAME_MAX_ENCODED
    return encoded


@dataclass(frozen=True)
class Frame:
    type: FrameType
    seq: int
    payload: bytes


@dataclass
class DecoderStats:
    frames: int = 0
    crc_errors: int = 0
    cobs_errors: int = 0
    short_frames: int = 0
    overflows: int = 0
    unknown_types: int = 0


@dataclass
class FrameDecoder:
    """Incremental decoder: feed bytes as they arrive; complete frames come back in order.

    A frame longer than the maximum encoded size is discarded up to the next delimiter, so a
    missing delimiter or a burst of garbage never costs the valid frame that follows.
    """

    stats: DecoderStats = field(default_factory=DecoderStats)
    _buf: bytearray = field(default_factory=bytearray)
    _discarding: bool = False

    def feed(self, data: Iterable[int]) -> list[Frame]:
        frames: list[Frame] = []
        for byte in data:
            if byte != DELIMITER:
                if self._discarding:
                    continue
                self._buf.append(byte)
                if len(self._buf) > FRAME_MAX_ENCODED - 1:
                    self.stats.overflows += 1
                    self._buf.clear()
                    self._discarding = True
                continue
            if self._discarding:
                self._discarding = False
                continue
            if self._buf:
                frame = self._finish(bytes(self._buf))
                self._buf.clear()
                if frame is not None:
                    frames.append(frame)
        return frames

    def _finish(self, encoded: bytes) -> Frame | None:
        try:
            raw = cobs_decode(encoded)
        except CobsError:
            self.stats.cobs_errors += 1
            return None
        if len(raw) < _RAW_MIN:
            self.stats.short_frames += 1
            return None
        body, crc = raw[:-2], int.from_bytes(raw[-2:], "little")
        if crc16_ccitt_false(body) != crc:
            self.stats.crc_errors += 1
            return None
        try:
            frame_type = FrameType(body[0])
        except ValueError:
            self.stats.unknown_types += 1
            return None
        self.stats.frames += 1
        return Frame(frame_type, body[1], body[2:])


# Frame payloads. The gateway forwards LoRa packets untouched; these are its own fields.

_RADIO_RX: Final = struct.Struct("<hbiI")
_RADIO_TX: Final = struct.Struct("<H")
_TX_RESULT: Final = struct.Struct("<HBH")
_HELLO: Final = struct.Struct("<IBBBB")
_HEARTBEAT: Final = struct.Struct("<IIIIIB")

RADIO_RX_HEADER_LEN: Final = _RADIO_RX.size  # 11
RADIO_TX_HEADER_LEN: Final = _RADIO_TX.size  # 2


class PayloadError(ValueError):
    pass


@dataclass(frozen=True)
class RadioRx:
    rssi_dbm_x10: int
    snr_db_x4: int
    freq_err_hz: int
    gw_uptime_ms: int
    packet: bytes

    def encode(self) -> bytes:
        head = _RADIO_RX.pack(
            self.rssi_dbm_x10, self.snr_db_x4, self.freq_err_hz, self.gw_uptime_ms
        )
        return head + self.packet

    @classmethod
    def decode(cls, payload: bytes) -> "RadioRx":
        if len(payload) <= _RADIO_RX.size:
            raise PayloadError("RADIO_RX without a packet")
        rssi, snr, freq_err, uptime = _RADIO_RX.unpack_from(payload)
        return cls(rssi, snr, freq_err, uptime, payload[_RADIO_RX.size :])


@dataclass(frozen=True)
class RadioTx:
    tx_ref: int
    packet: bytes

    def encode(self) -> bytes:
        return _RADIO_TX.pack(self.tx_ref) + self.packet

    @classmethod
    def decode(cls, payload: bytes) -> "RadioTx":
        if len(payload) <= _RADIO_TX.size:
            raise PayloadError("RADIO_TX without a packet")
        (tx_ref,) = _RADIO_TX.unpack_from(payload)
        return cls(tx_ref, payload[_RADIO_TX.size :])


@dataclass(frozen=True)
class TxResult:
    tx_ref: int
    status: TxStatus
    airtime_ms: int

    def encode(self) -> bytes:
        return _TX_RESULT.pack(self.tx_ref, self.status, self.airtime_ms)

    @classmethod
    def decode(cls, payload: bytes) -> "TxResult":
        if len(payload) != _TX_RESULT.size:
            raise PayloadError("TX_RESULT must be 5 bytes")
        tx_ref, status, airtime = _TX_RESULT.unpack(payload)
        try:
            return cls(tx_ref, TxStatus(status), airtime)
        except ValueError:
            raise PayloadError(f"unknown TX status {status}") from None


@dataclass(frozen=True)
class Hello:
    boot_id: int
    fw_major: int
    fw_minor: int
    fw_patch: int
    radio_profile_id: int

    def encode(self) -> bytes:
        return _HELLO.pack(
            self.boot_id, self.fw_major, self.fw_minor, self.fw_patch, self.radio_profile_id
        )

    @classmethod
    def decode(cls, payload: bytes) -> "Hello":
        if len(payload) != _HELLO.size:
            raise PayloadError("HELLO must be 8 bytes")
        return cls(*_HELLO.unpack(payload))


@dataclass(frozen=True)
class Heartbeat:
    rx_ok: int
    rx_crc_errors: int
    tx_ok: int
    tx_failed: int
    serial_errors: int
    queue_depth: int

    def encode(self) -> bytes:
        return _HEARTBEAT.pack(
            self.rx_ok,
            self.rx_crc_errors,
            self.tx_ok,
            self.tx_failed,
            self.serial_errors,
            self.queue_depth,
        )

    @classmethod
    def decode(cls, payload: bytes) -> "Heartbeat":
        if len(payload) != _HEARTBEAT.size:
            raise PayloadError("HEARTBEAT must be 21 bytes")
        return cls(*_HEARTBEAT.unpack(payload))


def decode_log(payload: bytes) -> str:
    """LOG frames carry UTF-8 text; invalid sequences are replaced, never raised."""
    return payload.decode("utf-8", errors="replace")


def check_hello_req(payload: bytes) -> None:
    if payload:
        raise PayloadError("HELLO_REQ has no payload")
