"""A scripted fleet of fake trackers behind a fake gateway, driven by a clock (plan Phase 5).

`Scenario` decides what the gateway says to ingest at each moment: status reports at the
tracker cadence with jitter (spec section 8), SOS and man-down events retried with the urgent
backoff until acknowledged, relayed traffic, and, on demand, replays, tampered copies, unknown
senders, forgeries, and line noise. It never sleeps or touches a port; the caller feeds it the
time and the bytes ingest wrote, and writes back what it returns. That keeps every run
reproducible from its seed, and lets the same code drive tests and `tools/fake-tracker/`.
"""

import random
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Final

from fireteam_link.fake_tracker import tamper
from fireteam_link.fake_tracker.gateway import FakeGateway, GatewayConfig
from fireteam_link.fake_tracker.tracker import FakeTracker, Fix
from fireteam_link.protocol.constants import HEARTBEAT_INTERVAL_MS, MsgType
from fireteam_link.protocol.packet import parse_header
from fireteam_link.protocol.timing import status_interval_ms, urgent_wait_ms

ATTACKS: Final = ("replay", "tamper", "unknown", "wrong_key", "noise")
UNKNOWN_SENDER: Final = 250  # a tracker ID the keystore never holds


@dataclass(frozen=True)
class ScenarioConfig:
    trackers: tuple[int, ...] = (1, 2, 3)
    relays: dict[int, int] = field(default_factory=lambda: {3: 1})  # tracker -> its relay
    still: frozenset[int] = frozenset()  # trackers that report at the still cadence
    key_ver: int = 1
    net_id: int = 1
    sos: dict[int, int] = field(default_factory=dict)  # tracker -> ms after start
    man_down: dict[int, int] = field(default_factory=dict)
    attacks: dict[str, int] = field(default_factory=dict)  # kind -> interval in ms
    time_scale: float = 1.0  # 10 runs every interval ten times faster
    downlink_loss: float = 0.0  # chance a downlink never reaches its tracker
    origin: tuple[int, int] = (405_000_000, -740_000_000)  # lat_e7, lon_e7
    seed: int = 1

    def __post_init__(self) -> None:
        unknown = set(self.attacks) - set(ATTACKS)
        if unknown:
            raise ValueError(f"unknown attack kinds: {sorted(unknown)}")
        for dev_id, relay in self.relays.items():
            if dev_id not in self.trackers or relay not in self.trackers or dev_id == relay:
                raise ValueError(f"relay {relay} for tracker {dev_id} must be another tracker")
        for name, events in (("sos", self.sos), ("man_down", self.man_down)):
            if set(events) - set(self.trackers):
                raise ValueError(f"{name} names a tracker that is not in the scenario")
        if self.time_scale <= 0:
            raise ValueError("time_scale must be positive")
        if not 0 <= self.downlink_loss <= 1:
            raise ValueError("downlink_loss must be between 0 and 1")


@dataclass
class _Urgent:
    tracker: FakeTracker
    event_type: MsgType
    due_ms: int
    attempts: int = 0


class Scenario:
    def __init__(self, config: ScenarioConfig) -> None:
        self.config = config
        self.rng = random.Random(config.seed)
        self.gateway = FakeGateway(
            GatewayConfig(downlink_loss=config.downlink_loss, seed=config.seed)
        )
        self.trackers = {
            dev_id: self.gateway.add(
                FakeTracker(dev_id, config.key_ver, net_id=config.net_id),
                config.relays.get(dev_id),
            )
            for dev_id in config.trackers
        }
        self.captured: list[bytes] = []  # genuine packets an attacker recorded
        self.sent: Counter[str] = Counter()  # genuine transmissions by message type
        self.injected: Counter[str] = Counter()  # attacks by kind
        self.urgent: list[_Urgent] = []
        self._start: int | None = None
        self._next_status: dict[int, int] = {}
        self._next_attack: dict[str, int] = {}
        self._pending_events: list[tuple[int, int, MsgType]] = []
        self._next_heartbeat = 0
        self._last_ms = 0
        self._fix_count: Counter[int] = Counter()

    def _scaled(self, ms: int) -> int:
        return max(1, round(ms / self.config.time_scale))

    def _word(self) -> int:
        return self.rng.getrandbits(32)

    def start(self, now_ms: int) -> None:
        """Starts the clock: the first report of each tracker is spread over the first seconds.

        The gateway answers ingest's `HELLO_REQ` itself, through `receive`.
        """
        c = self.config
        self._start = self._last_ms = now_ms
        for i, dev_id in enumerate(c.trackers):
            self._next_status[dev_id] = now_ms + self._scaled(500 + 1500 * i)
        for kind, interval in c.attacks.items():
            if interval > 0:
                self._next_attack[kind] = now_ms + self._scaled(interval)
        events = [(at, d, MsgType.SOS) for d, at in c.sos.items()]
        events += [(at, d, MsgType.MAN_DOWN) for d, at in c.man_down.items()]
        self._pending_events = sorted(
            (now_ms + self._scaled(at), d, kind) for at, d, kind in events
        )
        self._next_heartbeat = now_ms + self._scaled(HEARTBEAT_INTERVAL_MS)

    def step(self, now_ms: int) -> bytes:
        """Everything the gateway sends to ingest up to `now_ms`, in time order."""
        if self._start is None:
            raise RuntimeError("call start() first")
        self.gateway.uptime_ms += max(0, now_ms - self._last_ms)
        self._last_ms = now_ms
        out = bytearray()
        while self._pending_events and self._pending_events[0][0] <= now_ms:
            _, dev_id, event_type = self._pending_events.pop(0)
            tracker = self.trackers[dev_id]
            tracker.start_event(event_type)
            self.urgent.append(_Urgent(tracker, event_type, now_ms))
        for event in self.urgent:
            if event.tracker.acked(event.event_type) or event.due_ms > now_ms:
                continue
            out += self._transmit(event.tracker, event.tracker.urgent_attempt(event.event_type))
            event.attempts += 1
            event.due_ms = now_ms + self._scaled(urgent_wait_ms(event.attempts, self._word()))
        for dev_id, due in self._next_status.items():
            if due <= now_ms:
                moving = dev_id not in self.config.still
                tracker = self.trackers[dev_id]
                out += self._transmit(
                    tracker, tracker.status(self._fix(dev_id, now_ms), moving=moving)
                )
                interval = status_interval_ms(moving, self._word())
                self._next_status[dev_id] = now_ms + self._scaled(interval)
        for kind, due in self._next_attack.items():
            if due <= now_ms:
                out += self._attack(kind)
                self._next_attack[kind] = now_ms + self._scaled(self.config.attacks[kind])
        if self._next_heartbeat <= now_ms:
            out += self.gateway.heartbeat()
            self._next_heartbeat = now_ms + self._scaled(HEARTBEAT_INTERVAL_MS)
        return bytes(out)

    def receive(self, data: bytes) -> bytes:
        """Bytes ingest wrote; returns the gateway's answers and any tracker replies."""
        out = bytearray(self.gateway.feed(data))
        for reply in self.gateway.take_replies():
            self.sent[MsgType.COMMAND_ACK.name] += 1
            self.captured.append(reply)
            out += self.gateway.uplink(reply)
        return bytes(out)

    def _fix(self, dev_id: int, now_ms: int) -> Fix:
        """A fix that walks north-east, one step per report, the trackers 100 m apart."""
        self._fix_count[dev_id] += 1
        step = self._fix_count[dev_id] * 20
        lat, lon = self.config.origin
        return Fix(now_ms // 1000 - 1, lat + step + 9000 * dev_id, lon + step, 140, 9, 10)

    def _transmit(self, tracker: FakeTracker, packet: bytes) -> bytes:
        self.captured.append(packet)
        self.sent[parse_header(packet).type.name] += 1
        return self.gateway.uplink(packet)

    def _attack(self, kind: str) -> bytes:
        self.injected[kind] += 1
        g = self.gateway
        if kind == "replay" and self.captured:
            return g.uplink(self.rng.choice(self.captured))
        if kind == "tamper" and self.captured:
            index = self.rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 10, 20, -1])
            return g.uplink(tamper.flip(self.rng.choice(self.captured), index))
        if kind == "unknown":
            return g.uplink(
                tamper.unknown_sender(
                    UNKNOWN_SENDER, self.rng.randrange(1, 1 << 20), self.config.net_id
                )
            )
        if kind == "wrong_key" and len(self.trackers) > 1:
            claimed, sealed = self.rng.sample(sorted(self.trackers), 2)
            return g.uplink(
                tamper.wrong_key(
                    claimed, sealed, self.rng.randrange(1, 1 << 20), self.config.net_id
                )
            )
        if kind == "noise":
            return tamper.garbage(self.rng.randrange(1, 300), self.rng.randrange(1 << 16)) + b"\0"
        self.injected[kind] -= 1  # nothing to replay or tamper with yet
        return b""

    def summary(self) -> dict[str, Any]:
        """What the scenario did, as JSON-ready values."""
        return {
            "sent": dict(sorted(self.sent.items())),
            "injected": dict(sorted(self.injected.items())),
            "urgent": [
                {
                    "dev_id": e.tracker.dev_id,
                    "type": e.event_type.name,
                    "attempts": e.attempts,
                    "acked": e.tracker.acked(e.event_type),
                }
                for e in self.urgent
            ],
            "messages": {d: t.messages for d, t in self.trackers.items() if t.messages},
            "downlinks": len(self.gateway.received_tx),
            "hello_requests": self.gateway.hello_requests,
        }


def keystore(config: ScenarioConfig) -> list[dict[str, Any]]:
    """The ingest keystore entries for the scenario's trackers, with the test keys."""
    return [
        {
            "dev_id": d,
            "label": f"Fake tracker {d}",
            "key_ver": config.key_ver,
            "aes_key": t.key.hex(),
            "enabled": True,
        }
        for d, t in sorted(Scenario(config).trackers.items())
    ]
