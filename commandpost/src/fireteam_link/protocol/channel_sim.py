"""Channel simulation for the retry, backoff, and jitter values (decision 0005).

A seeded discrete-event model of one shared LoRa channel on profile FL1:

- Three trackers and the gateway. Trackers 1 and 2 reach the gateway directly; tracker 3 is beyond
  direct range and reaches it only through tracker 2, which has relaying enabled (the proposal's
  relay test: one tracker out of range with a teammate in between).
- All three trackers press SOS at the same moment, on top of normal `STATUS` traffic.
- Pure ALOHA collisions with no capture effect: overlapping transmissions audible at a receiver
  are both lost there, and a node cannot receive while it transmits. Every link also drops a
  packet independently with probability `link_loss`.
- Every transmitter runs channel activity detection first and retries up to 3 times with a
  random 50 to 150 ms wait; if the channel stays busy, that attempt is skipped.
- Packets are real: built and parsed with the reference codec, relayed by the reference relay
  rules, deduplicated by the reference replay window and urgent-event registry, and timed by the
  reference retry functions.

Latency is measured from the start of the SOS button press (including the 1.5 s hold) to the
alert on the dashboard (first accepted copy at the gateway plus the Pi and browser budget of the
Pi-and-browser plan). Run as a script for the full report:

    uv run python -m fireteam_link.protocol.channel_sim
"""

import heapq
import random
import statistics
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Final

from fireteam_link.protocol.airtime import time_on_air_ms
from fireteam_link.protocol.constants import (
    ADDR_COMMAND_POST,
    BUTTON_DEBOUNCE_MS,
    BUTTON_POLL_MS,
    CAD_RETRIES,
    CAD_WAIT_MAX_MS,
    CAD_WAIT_MIN_MS,
    COMMAND_STAGGER_MS,
    SOS_HOLD_MS,
    MsgType,
    StatusFlag,
)
from fireteam_link.protocol.ids import TrackerCommandWindow, UrgentEventRegistry, UrgentVerdict
from fireteam_link.protocol.packet import (
    CommandAckBody,
    CommandBody,
    EventAckBody,
    Header,
    StatusBody,
    UrgentBody,
    decode_packet,
    encode_packet,
)
from fireteam_link.protocol.relay import Relay, RelayVerdict, relayed_copy
from fireteam_link.protocol.replay import Replay, ReplayWindow
from fireteam_link.protocol.timing import (
    ack_delay_ms,
    command_wait_ms,
    relay_delay_ms,
    status_interval_ms,
    urgent_wait_ms,
)

NET_ID: Final = 1
GATEWAY: Final = ADDR_COMMAND_POST
TRACKERS: Final = (1, 2, 3)
RELAY_NODE: Final = 2
DIRECT: Final = frozenset({(0, 1), (0, 2), (1, 2), (2, 3)})  # tracker 3 hears only tracker 2
PI_UPLINK_BUDGET_MS: Final = 175  # RADIO_RX to alert drawn, Pi-and-browser plan section 11
PI_DOWNLINK_MS: Final = 100  # ingest, state, ingest, then RADIO_TX
INPUT_DELAY_MS: Final = SOS_HOLD_MS + BUTTON_DEBOUNCE_MS + BUTTON_POLL_MS
SIM_KEYS: Final = {dev: bytes([dev]) * 16 for dev in TRACKERS}  # simulation only


def in_range(a: int, b: int) -> bool:
    return (min(a, b), max(a, b)) in DIRECT


@dataclass(order=True)
class _Event:
    time: float
    seq: int
    action: Callable[[], None] = field(compare=False)


@dataclass
class _Tx:
    sender: int
    start: float
    end: float
    packet: bytes


@dataclass
class _Urgent:
    event_id: int
    pressed_at: float
    attempts: int = 0
    acked_at: float | None = None
    attempts_after_ack: int = 0


@dataclass
class TrialResult:
    alert_latency_ms: dict[int, float]  # tracker -> SOS press to alert, ms
    sos_attempts: dict[int, int]
    attempts_after_ack: dict[int, int]  # attempts started after the matching EVENT_ACK arrived
    acked: dict[int, bool]
    command_attempts: dict[int, int]
    command_acked: dict[int, bool]


class _Sim:
    def __init__(self, rng: random.Random, link_loss: float, unreachable: frozenset[int]) -> None:
        self.rng = rng
        self.link_loss = link_loss
        self.unreachable = unreachable  # trackers switched off, for the command limit check
        self.now = 0.0
        self.queue: list[_Event] = []
        self.seq = 0
        self.txs: list[_Tx] = []
        self.busy_until: dict[int, float] = {}
        self.counters = {n: 0 for n in (GATEWAY, *TRACKERS)}
        self.relay = Relay(self_id=RELAY_NODE, net_id=NET_ID)
        self.pi_windows = {dev: ReplayWindow() for dev in TRACKERS}
        self.tracker_windows = {dev: ReplayWindow() for dev in TRACKERS}
        self.registry = UrgentEventRegistry()
        self.urgent = {dev: _Urgent(event_id=dev * 10, pressed_at=0.0) for dev in TRACKERS}
        self.alert_at: dict[int, float] = {}
        self.cmd_windows = {dev: TrackerCommandWindow() for dev in TRACKERS}
        self.cmd_attempts = {dev: 0 for dev in TRACKERS}
        self.cmd_acked: dict[int, bool] = {dev: False for dev in TRACKERS}

    # Scheduling -------------------------------------------------------------------------

    def at(self, time: float, action: Callable[[], None]) -> None:
        self.seq += 1
        heapq.heappush(self.queue, _Event(time, self.seq, action))

    def word(self) -> int:
        return self.rng.getrandbits(32)

    def run(self, until_ms: float) -> None:
        while self.queue and self.queue[0].time <= until_ms:
            event = heapq.heappop(self.queue)
            self.now = event.time
            event.action()

    # Radio ------------------------------------------------------------------------------

    def channel_busy(self, node: int) -> bool:
        return any(
            tx.start <= self.now < tx.end and (tx.sender == node or in_range(tx.sender, node))
            for tx in self.txs
        )

    def send(
        self, node: int, packet: bytes, still_wanted: Callable[[], bool] = lambda: True
    ) -> None:
        """Channel activity detection, then transmit. An attempt whose CAD never clears is skipped.

        `still_wanted` is checked again after every CAD wait, so an SOS attempt waiting for a
        busy channel is dropped when its acknowledgment arrives in the meantime.
        """

        def attempt(tries: int) -> None:
            if not still_wanted():
                return
            if node in self.unreachable:
                return  # a switched-off node sends nothing
            if self.channel_busy(node) or self.busy_until.get(node, 0.0) > self.now:
                if tries < CAD_RETRIES:
                    wait = self.rng.uniform(CAD_WAIT_MIN_MS, CAD_WAIT_MAX_MS)
                    self.at(self.now + wait, lambda: attempt(tries + 1))
                return
            tx = _Tx(node, self.now, self.now + time_on_air_ms(len(packet)), packet)
            self.txs.append(tx)
            self.busy_until[node] = tx.end
            self.at(tx.end, lambda: self.deliver(tx))
            self.on_air(tx)

        attempt(0)

    def on_air(self, tx: _Tx) -> None:
        """Bookkeeping for the retry-stop check: an SOS on air after its ACK arrived."""
        own_sos = tx.packet[0] & 0x1F == MsgType.SOS and tx.packet[2] == tx.sender
        if tx.sender in self.urgent and own_sos:
            u = self.urgent[tx.sender]
            if u.acked_at is not None and tx.start >= u.acked_at:
                u.attempts_after_ack += 1

    def deliver(self, tx: _Tx) -> None:
        for node in (GATEWAY, *TRACKERS):
            if node == tx.sender or not in_range(node, tx.sender) or node in self.unreachable:
                continue
            collided = any(
                other is not tx
                and other.start < tx.end
                and tx.start < other.end
                and (other.sender == node or in_range(other.sender, node))
                for other in self.txs
            )
            if collided or self.rng.random() < self.link_loss:
                continue
            self.receive(node, tx.packet)
        self.txs = [t for t in self.txs if t.end > self.now - 1000]

    def next_counter(self, node: int) -> int:
        self.counters[node] += 1
        return self.counters[node]

    def header(self, msg_type: MsgType, src: int, dst: int) -> Header:
        return Header(msg_type, NET_ID, src, dst, self.next_counter(src), last_hop=src)

    def receive(self, node: int, packet: bytes) -> None:
        if node == GATEWAY:
            self.pi_receive(packet)
            return
        p = decode_packet_unchecked(packet)
        if p is not None and p.dst == node:
            self.tracker_receive(node, packet)
        elif node == RELAY_NODE and self.relay.check(packet, int(self.now)) is RelayVerdict.RELAY:
            copy = relayed_copy(packet, RELAY_NODE)
            self.at(self.now + relay_delay_ms(self.word()), lambda: self.send(node, copy))

    # Trackers ---------------------------------------------------------------------------

    def start_status(self, dev: int) -> None:
        def report() -> None:
            u = self.urgent[dev]
            flags = StatusFlag.MOVING
            if dev == RELAY_NODE:
                flags |= StatusFlag.RELAY_ENABLED
            if u.pressed_at <= self.now and u.acked_at is None:
                flags |= StatusFlag.SOS_ACTIVE
            body = StatusBody(0, 0, 0, 140, 0xFF, 0, 4000, flags)
            self.send(dev, encode_packet(self.header(MsgType.STATUS, dev, 0), body, SIM_KEYS[dev]))
            self.at(self.now + status_interval_ms(True, self.word()), report)

        self.at(self.rng.uniform(0, 10_000) - 10_000, report)

    def press_sos(self, dev: int, pressed_at: float) -> None:
        u = self.urgent[dev]
        u.pressed_at = pressed_at

        def attempt() -> None:
            if u.acked_at is not None:
                return  # stopped by the matching EVENT_ACK
            u.attempts += 1
            body = UrgentBody(u.event_id, min(u.attempts, 255), 0, 0, 0, StatusFlag.SOS_ACTIVE)
            packet = encode_packet(self.header(MsgType.SOS, dev, 0), body, SIM_KEYS[dev])
            self.send(dev, packet, still_wanted=lambda: u.acked_at is None)
            self.at(self.now + urgent_wait_ms(u.attempts, self.word()), attempt)

        self.at(pressed_at + INPUT_DELAY_MS, attempt)

    def tracker_receive(self, dev: int, packet: bytes) -> None:
        pkt = decode_packet(packet, SIM_KEYS[dev], NET_ID)
        window = self.tracker_windows[dev]
        if window.check(pkt.header.counter) is not Replay.NEW:
            return
        window.accept(pkt.header.counter)
        body = pkt.body
        if isinstance(body, EventAckBody):
            u = self.urgent[dev]
            if body.event_id == u.event_id and body.event_type is MsgType.SOS:
                u.acked_at = u.acked_at if u.acked_at is not None else self.now
        elif isinstance(body, CommandBody):
            outcome = self.cmd_windows[dev].receive(body.cmd_id)
            ack = CommandAckBody(body.cmd_id, outcome.result)
            reply = encode_packet(self.header(MsgType.COMMAND_ACK, dev, 0), ack, SIM_KEYS[dev])
            self.at(self.now + ack_delay_ms(self.word()), lambda: self.send(dev, reply))

    # Command post -----------------------------------------------------------------------

    def pi_receive(self, packet: bytes) -> None:
        p = decode_packet_unchecked(packet)
        if p is None or p.src not in SIM_KEYS:
            return  # step 2: a relayed copy of the Pi's own downlink is not from a tracker
        pkt = decode_packet(packet, SIM_KEYS[p.src], NET_ID)
        window = self.pi_windows[p.src]
        if window.check(pkt.header.counter) is not Replay.NEW:
            return  # the other copy of a transmission already counted
        window.accept(pkt.header.counter)
        body = pkt.body
        if isinstance(body, UrgentBody):
            verdict = self.registry.record(p.src, 1, body.event_id, pkt.header.type, int(self.now))
            if verdict is UrgentVerdict.NEW_EVENT:
                self.alert_at[p.src] = self.now + PI_UPLINK_BUDGET_MS
            ack = EventAckBody(body.event_id, pkt.header.type)
            reply = encode_packet(self.header(MsgType.EVENT_ACK, 0, p.src), ack, SIM_KEYS[p.src])
            delay = PI_DOWNLINK_MS + ack_delay_ms(self.word())
            self.at(self.now + delay, lambda: self.send(GATEWAY, reply))
        elif isinstance(body, CommandAckBody):
            self.cmd_acked[p.src] = True

    def send_command(self, dev: int, start: float) -> None:
        def attempt() -> None:
            if self.cmd_acked[dev]:
                return
            self.cmd_attempts[dev] += 1
            n = self.cmd_attempts[dev]
            body = CommandBody(cmd_id=1, attempt=n, text=b"Hold at checkpoint B")
            packet = encode_packet(self.header(MsgType.COMMAND, 0, dev), body, SIM_KEYS[dev])
            self.send(GATEWAY, packet)
            wait = command_wait_ms(n, self.word())
            if wait is not None:
                self.at(self.now + wait, attempt)

        self.at(start, attempt)


@dataclass(frozen=True)
class _Peek:
    src: int
    dst: int


def decode_packet_unchecked(packet: bytes) -> _Peek | None:
    """What a receiver can see before decrypting: the addressing in the header."""
    if len(packet) < 10:
        return None
    return _Peek(packet[2], packet[3])


def run_trial(
    seed: int, link_loss: float = 0.1, unreachable: frozenset[int] = frozenset()
) -> TrialResult:
    sim = _Sim(random.Random(seed), link_loss, unreachable)
    for dev in TRACKERS:
        sim.start_status(dev)
    for dev in TRACKERS:
        sim.press_sos(dev, pressed_at=0.0)
    for i, dev in enumerate(TRACKERS):  # an operator message to everyone, 300 ms stagger
        sim.send_command(dev, 30_000 + i * COMMAND_STAGGER_MS)

    sim.run(until_ms=240_000)
    latencies: dict[int, float] = {
        dev: sim.alert_at[dev] - sim.urgent[dev].pressed_at
        for dev in TRACKERS
        if dev in sim.alert_at
    }
    return TrialResult(
        alert_latency_ms=latencies,
        sos_attempts={dev: sim.urgent[dev].attempts for dev in TRACKERS},
        attempts_after_ack={dev: sim.urgent[dev].attempts_after_ack for dev in TRACKERS},
        acked={dev: sim.urgent[dev].acked_at is not None for dev in TRACKERS},
        command_attempts=dict(sim.cmd_attempts),
        command_acked=dict(sim.cmd_acked),
    )


@dataclass(frozen=True)
class SimSummary:
    trials: int
    link_loss: float
    direct_median_ms: float
    direct_p95_ms: float
    relayed_median_ms: float
    relayed_p95_ms: float
    alerts_missing: int
    unacked_events: int
    max_sos_attempts: int
    attempts_after_ack: int
    max_command_attempts: int
    commands_unconfirmed: int


def summarize(trials: int = 500, seed: int = 20261119, link_loss: float = 0.1) -> SimSummary:
    master = random.Random(seed)
    direct: list[float] = []
    relayed: list[float] = []
    missing = unacked = after_ack = unconfirmed = 0
    max_sos = max_cmd = 0
    for _ in range(trials):
        r = run_trial(master.getrandbits(64), link_loss)
        for dev in TRACKERS:
            if dev not in r.alert_latency_ms:
                missing += 1
                continue
            (relayed if dev == 3 else direct).append(r.alert_latency_ms[dev])
        unacked += sum(not v for v in r.acked.values())
        unconfirmed += sum(not v for v in r.command_acked.values())
        after_ack += sum(r.attempts_after_ack.values())
        max_sos = max(max_sos, *r.sos_attempts.values())
        max_cmd = max(max_cmd, *r.command_attempts.values())
    return SimSummary(
        trials=trials,
        link_loss=link_loss,
        direct_median_ms=statistics.median(direct),
        direct_p95_ms=statistics.quantiles(direct, n=20)[18],
        relayed_median_ms=statistics.median(relayed),
        relayed_p95_ms=statistics.quantiles(relayed, n=20)[18],
        alerts_missing=missing,
        unacked_events=unacked,
        max_sos_attempts=max_sos,
        attempts_after_ack=after_ack,
        max_command_attempts=max_cmd,
        commands_unconfirmed=unconfirmed,
    )


def command_limit_trial(seed: int = 7) -> int:
    """Command attempts to a tracker that is switched off: must stop at exactly 8."""
    r = run_trial(seed, link_loss=0.0, unreachable=frozenset({1}))
    if r.command_acked[1]:
        raise AssertionError("a switched-off tracker cannot acknowledge")
    return r.command_attempts[1]


def main() -> None:
    for loss in (0.0, 0.1, 0.2):
        s = summarize(link_loss=loss)
        print(
            f"link loss {loss:.0%}, {s.trials} trials: "
            f"direct median {s.direct_median_ms:.0f} ms (p95 {s.direct_p95_ms:.0f}), "
            f"relayed median {s.relayed_median_ms:.0f} ms (p95 {s.relayed_p95_ms:.0f}), "
            f"alerts missing {s.alerts_missing}, events never acked {s.unacked_events}, "
            f"max SOS attempts {s.max_sos_attempts}, attempts after ACK {s.attempts_after_ack}, "
            f"max command attempts {s.max_command_attempts}"
        )
    print(f"command attempts to a switched-off tracker: {command_limit_trial()}")


if __name__ == "__main__":
    main()
