"""Serial links to the bring-up firmware: the tracker's bench console and the gateway's frames."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

import serial

from fireteam_link.bench.records import parse_record
from fireteam_link.protocol.constants import FrameType
from fireteam_link.protocol.framing import (
    Frame,
    FrameDecoder,
    Heartbeat,
    Hello,
    RadioRx,
    RadioTx,
    TxResult,
    decode_log,
    encode_frame,
)

Record = dict[str, Any]


class TrackerConsole:
    """The tracker's USB Serial/JTAG console: commands in, `@{...}` records out."""

    def __init__(self, port: str, baud: int = 115200) -> None:
        self.port = port
        self.baud = baud
        self.serial = serial.serial_for_url(port, baudrate=baud, timeout=0.1)
        self._buffer = b""

    def close(self) -> None:
        self.serial.close()

    def reopen(self, seconds: float = 15.0) -> None:
        """Reconnects after the board restarts, which re-enumerates its USB port."""
        self.serial.close()
        deadline = time.monotonic() + seconds
        while True:
            try:
                self.serial = serial.serial_for_url(self.port, baudrate=self.baud, timeout=0.1)
                self._buffer = b""
                return
            except serial.SerialException:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.25)

    def command(self, line: str) -> None:
        self.serial.write(line.encode("ascii") + b"\r\n")
        self.serial.flush()

    def records(self, seconds: float) -> list[Record]:
        """Every record printed in the next `seconds`."""
        out: list[Record] = []

        def keep(record: Record) -> bool:
            out.append(record)
            return False

        self.read_until(keep, seconds)
        return out

    def read_until(self, stop: Callable[[Record], bool], seconds: float) -> Record | None:
        """Reads records until `stop` accepts one (returned) or the time runs out (None)."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self._buffer += self.serial.read(512)
            *lines, self._buffer = self._buffer.split(b"\n")
            for raw in lines:
                record = parse_record(raw.decode("utf-8", errors="replace"))
                if record is not None and stop(record):
                    return record
        return None

    def ask(self, line: str, kind: str, seconds: float = 3.0) -> Record:
        """Sends a command and returns the first record of type `kind` that answers it."""
        self.command(line)
        record = self.read_until(lambda r: r["t"] in (kind, "error"), seconds)
        if record is None:
            raise TimeoutError(f"no {kind} record after {line!r}")
        if record["t"] == "error":
            raise RuntimeError(f"{line!r}: {record.get('err')}")
        return record


class GatewayLink:
    """The gateway's framed USB link (spec section 6)."""

    def __init__(self, port: str, baud: int = 115200) -> None:
        self.port = port
        self.baud = baud
        self.serial = serial.serial_for_url(port, baudrate=baud, timeout=0.05)
        self.decoder = FrameDecoder()
        self.hello: Hello | None = None
        self.heartbeat: Heartbeat | None = None
        self.records: list[Record] = []
        self.logs: list[str] = []
        self.rx: list[RadioRx] = []
        self.results: dict[int, TxResult] = {}
        self.seq = 0
        self._radio_part: tuple[int, Record] | None = None

    def close(self) -> None:
        self.serial.close()

    def reopen(self) -> None:
        self.serial = serial.serial_for_url(self.port, baudrate=self.baud, timeout=0.05)
        self.decoder = FrameDecoder()
        self._radio_part = None

    def send(self, frame_type: FrameType, payload: bytes = b"") -> None:
        self.serial.write(encode_frame(frame_type, self.seq, payload))
        self.seq = (self.seq + 1) & 0xFF

    def transmit(self, tx_ref: int, packet: bytes) -> None:
        self.send(FrameType.RADIO_TX, RadioTx(tx_ref, packet).encode())

    def poll(self, seconds: float) -> list[Frame]:
        """Reads frames for `seconds`, keeping the latest HELLO, HEARTBEAT, and every RADIO_RX."""
        frames: list[Frame] = []
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            for frame in self.decoder.feed(self.serial.read(1024)):
                frames.append(frame)
                self._keep(frame)
        return frames

    def _keep(self, frame: Frame) -> None:
        kind = frame.type
        if kind == FrameType.HELLO:
            self.hello = Hello.decode(frame.payload)
            self._radio_part = None
        elif kind == FrameType.HEARTBEAT:
            self.heartbeat = Heartbeat.decode(frame.payload)
        elif kind == FrameType.RADIO_RX:
            self.rx.append(RadioRx.decode(frame.payload))
        elif kind == FrameType.TX_RESULT:
            result = TxResult.decode(frame.payload)
            self.results[result.tx_ref] = result
        elif kind == FrameType.LOG:
            text = decode_log(frame.payload)
            record = parse_record(text)
            if record is not None and record["t"] == "radio_part":
                identity = record.get("id")
                part = record.get("part")
                fields = {k: v for k, v in record.items() if k not in ("t", "id", "part")}
                if part == 1 and isinstance(identity, int):
                    self._radio_part = (identity, fields)
                elif part == 2 and self._radio_part is not None:
                    previous_id, previous_fields = self._radio_part
                    self._radio_part = None
                    if identity == previous_id:
                        self.records.append({"t": "radio", **previous_fields, **fields})
                return
            if record is not None:
                self.records.append(record)
            else:
                self.logs.append(text)

    def wait_hello(self, seconds: float = 5.0) -> Hello:
        self.hello = None
        self.send(FrameType.HELLO_REQ)
        deadline = time.monotonic() + seconds
        while self.hello is None and time.monotonic() < deadline:
            self.poll(0.1)
        if self.hello is None:
            raise TimeoutError("no HELLO from the gateway")
        return self.hello
