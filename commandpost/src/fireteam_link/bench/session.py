"""A Phase 3 bench session: trackers on their bench consoles and the gateway on its USB link.

The gateway runs the Phase 2 modem firmware, so this plays the command post's part (decision
0042): it decodes every uplink with the Phase 1 reference, answers SOS and MAN_DOWN with
EVENT_ACK, and, for a tracker forced into relay-only mode, discards the uplinks heard directly
from it so its traffic must come through a relay. Each tracker streams its evaluation log over
its console, so the session sees state rows and receive results as they happen.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from fireteam_link.analysis.tracker_log import LogRecord, parse_line
from fireteam_link.bench.air import CommandPost, Heard
from fireteam_link.bench.link import GatewayLink, Record, TrackerConsole
from fireteam_link.bench.packets import is_bench_packet
from fireteam_link.protocol.constants import UPLINK_TYPES, MsgType
from fireteam_link.protocol.packet import Packet, UrgentBody, parse_header


@dataclass
class Tracker:
    dev_id: int
    console: TrackerConsole
    log: list[LogRecord] = field(default_factory=list)
    log_errors: list[str] = field(default_factory=list)
    records: list[Record] = field(default_factory=list)

    def lines(self, since: int, kind: str | None = None) -> list[LogRecord]:
        return [r for r in self.log[since:] if kind is None or r.kind == kind]

    def rows(self, since: int) -> list[str]:
        return [str(r["row"]) for r in self.lines(since, "state")]


@dataclass(frozen=True)
class Uplink:
    at: float
    packet: Packet
    raw: bytes


@dataclass
class Session:
    gateway: GatewayLink
    post: CommandPost
    trackers: dict[int, Tracker]
    relay_only: int | None = None
    auto_ack: bool = True
    uplinks: list[Uplink] = field(default_factory=list)
    dropped_direct: int = 0
    decode_failures: list[str] = field(default_factory=list)
    sent: list[bytes] = field(default_factory=list)
    _tx_ref: int = 0

    def transmit(self, packet: bytes) -> None:
        self._tx_ref = (self._tx_ref + 1) & 0xFFFF
        self.gateway.transmit(self._tx_ref, packet)
        self.sent.append(packet)

    def pump(self, seconds: float) -> None:
        """Runs the command post's side for `seconds`."""
        deadline = time.monotonic() + seconds
        while True:
            self.gateway.poll(0.05)
            for rx in self.gateway.rx:
                self._heard(self.post.receive(rx))
            self.gateway.rx.clear()
            for tracker in self.trackers.values():
                for record in tracker.console.records(0.02):
                    self._record(tracker, record)
            if time.monotonic() >= deadline:
                return

    def pump_until(self, done: Callable[[], bool], seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while not done():
            if time.monotonic() >= deadline:
                return False
            self.pump(0.2)
        return True

    def _record(self, tracker: Tracker, record: Record) -> None:
        if record["t"] != "log":
            tracker.records.append(record)
            return
        try:
            tracker.log.append(parse_line(str(record["line"]), len(tracker.log) + 1))
        except ValueError as exc:
            tracker.log_errors.append(f"{exc}: {record['line']}")

    def _heard(self, heard: Heard) -> None:
        if heard.packet is None:
            if not is_bench_packet(heard.raw) and not _is_downlink_echo(heard.raw):
                self.decode_failures.append(f"{heard.reject}: {heard.raw.hex()}")
            return
        h = heard.packet.header
        if h.src == self.relay_only and h.hop_count == 0:
            self.dropped_direct += 1  # forced out of direct range: only relayed copies count
            return
        self.uplinks.append(Uplink(heard.at, heard.packet, heard.raw))
        body = heard.packet.body
        if self.auto_ack and isinstance(body, UrgentBody) and h.src in self.post.keys:
            self.transmit(self.post.event_ack(h.src, h.type, body.event_id))

    def from_tracker(self, dev_id: int, msg_type: MsgType, since: float = 0.0) -> list[Uplink]:
        return [
            u
            for u in self.uplinks
            if u.packet.header.src == dev_id and u.packet.header.type == msg_type and u.at >= since
        ]

    def ask(self, dev_id: int, command: str, kind: str = "ok") -> Record:
        """A console command, while the other links keep being served."""
        tracker = self.trackers[dev_id]
        tracker.console.command(command)
        found: list[Record] = []

        def answered() -> bool:
            for i, r in enumerate(tracker.records):
                if r["t"] in (kind, "error"):
                    found.append(tracker.records.pop(i))
                    return True
            return False

        if not self.pump_until(answered, 5.0):
            raise TimeoutError(f"tracker {dev_id}: no {kind} record after {command!r}")
        if found[0]["t"] == "error":
            raise RuntimeError(f"tracker {dev_id}: {command!r}: {found[0].get('err')}")
        return found[0]


def _is_downlink_echo(raw: bytes) -> bool:
    """A tracker relaying one of our own downlinks, which the gateway hears like any packet."""
    try:
        return parse_header(raw).type not in UPLINK_TYPES
    except ValueError:
        return False


def open_tracker(port: str) -> tuple[int, TrackerConsole, dict[str, Any]]:
    """Opens a bench console and returns the tracker's dev_id and its state record."""
    console = TrackerConsole(port)
    console.ask("stream health off", "ok")
    state = console.ask("state", "state")
    console.ask("log stream on", "ok")
    return int(state["dev_id"]), console, state
