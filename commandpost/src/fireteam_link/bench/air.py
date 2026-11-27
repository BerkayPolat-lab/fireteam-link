"""The command post's side of the air interface for Phase 3 bench runs (decision 0042).

Until ingest and the outbox exist (Phases 5 and 7), the bench scripts use this to decode every
uplink with the Phase 1 reference and to seal `EVENT_ACK` and `COMMAND` downlinks with the keys
from provisioning. It keeps no state between runs, so the downlink counter starts from the
clock: trackers keep their downlink window across reboots, and a counter below what they have
seen would be rejected as stale.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

from fireteam_link.protocol.constants import ADDR_COMMAND_POST, MsgType
from fireteam_link.protocol.framing import RadioRx
from fireteam_link.protocol.packet import (
    CommandBody,
    EventAckBody,
    Header,
    Malformed,
    Packet,
    encode_packet,
    receive_uplink,
)

DEFAULT_KEYSTORE = Path("/etc/fireteam-link/keystore.json")


def load_keystore(path: Path) -> dict[int, bytes]:
    """Enabled trackers' keys from the keystore of deploy/provisioning/README.md."""
    entries = json.loads(path.read_text())
    keys: dict[int, bytes] = {}
    for entry in entries:
        if entry.get("enabled", False):
            key = bytes.fromhex(entry["aes_key"])
            if len(key) != 16:
                raise ValueError(f"tracker {entry['dev_id']}: the key is not 16 bytes")
            keys[int(entry["dev_id"])] = key
    return keys


@dataclass(frozen=True)
class Heard:
    """One uplink as the gateway delivered it, with the time the Pi received it."""

    at: float
    raw: bytes
    rssi_dbm: float
    packet: Packet | None
    reject: str | None


@dataclass
class CommandPost:
    net_id: int
    keys: dict[int, bytes]
    downlink_counter: int = field(default_factory=lambda: int(time.time()))
    heard: list[Heard] = field(default_factory=list)

    def receive(self, rx: RadioRx, at: float | None = None) -> Heard:
        """Decodes one received packet; a reject is kept with its spec reason."""
        packet: Packet | None = None
        reject: str | None = None
        try:
            packet = receive_uplink(rx.packet, self.keys, self.net_id)
        except Malformed as exc:
            reject = exc.reason
        heard = Heard(
            time.monotonic() if at is None else at, rx.packet, rx.rssi_dbm_x10 / 10, packet, reject
        )
        self.heard.append(heard)
        return heard

    def _seal(self, dst: int, msg_type: MsgType, body: EventAckBody | CommandBody) -> bytes:
        self.downlink_counter += 1
        header = Header(
            type=msg_type,
            net_id=self.net_id,
            src=ADDR_COMMAND_POST,
            dst=dst,
            counter=self.downlink_counter,
            last_hop=ADDR_COMMAND_POST,
        )
        return encode_packet(header, body, self.keys[dst])

    def event_ack(self, dst: int, event_type: MsgType, event_id: int) -> bytes:
        return self._seal(dst, MsgType.EVENT_ACK, EventAckBody(event_id, event_type))

    def command(self, dst: int, cmd_id: int, attempt: int, text: str) -> bytes:
        return self._seal(dst, MsgType.COMMAND, CommandBody(cmd_id, attempt, text.encode("ascii")))
