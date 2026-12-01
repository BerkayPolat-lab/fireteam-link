"""Phase 5 gate, full-phase test (plan Phase 5 gate, item 1).

Fake-tracker drives three trackers, one of them heard only through a relay, for a 30-minute
mission on an accelerated clock, with tampered copies, replays, unknown senders, line noise,
a serial disconnect, a gateway restart, and an ingest restart. Doubles of the state service and
the outbox request acknowledgments and commands the way Phases 6 and 7 will. A subscriber then
checks that every valid transmission was published exactly once, every published message is
schema-valid, and nothing invalid leaked.
"""

import random
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import Message
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK, UP_COMMAND_ACK, UP_URGENT
from fireteam_link.fake_tracker import FakeTracker, Fix, tamper
from fireteam_link.protocol.constants import STATUS_MOVING_MS, MsgType
from fireteam_link.protocol.ids import UrgentEventRegistry, UrgentVerdict
from tests.ingest.conftest import KEY_VER, Rig, assert_valid, seed_delivery, seed_urgent_event

pytestmark = [pytest.mark.phase5, pytest.mark.req("P5-G01")]

MISSION_MS = 30 * 60_000
TICK_MS = 1000


class Mission:
    def __init__(self, rig: Rig, db_path: Path, seed: int) -> None:
        self.rig = rig
        self.db_path = db_path
        self.rng = random.Random(seed)
        self.trackers = [rig.tracker(1), rig.tracker(2), rig.tracker(3, via_relay=1)]
        self.captured: list[bytes] = []  # genuine packets an attacker recorded
        self.lost: set[str] = set()  # genuine transmissions that never reached ingest
        self.link_up = True
        self.registry = UrgentEventRegistry()
        self.events_recorded = 0
        self.next_delivery = 1
        self.state = rig.broker.client("state")
        self.outbox = rig.broker.client("outbox")
        self.state.subscribe(UP_URGENT, self._on_urgent)
        self.outbox.subscribe(UP_COMMAND_ACK, lambda m: None)
        self.injected = 0

    # Service doubles -----------------------------------------------------------------------

    def _on_urgent(self, message: Message) -> None:
        p = message.payload
        verdict = self.registry.record(
            p["dev_id"],
            p["key_ver"],
            p["body"]["event_id"],
            MsgType[p["type"]],
            p["received_at_ms"],
        )
        if verdict is UrgentVerdict.NEW_EVENT:
            seed_urgent_event(self.db_path, p["dev_id"], p["body"]["event_id"], p["type"])
            self.events_recorded += 1
        request = {
            "schema": DOWN_EVENT_ACK.schema,
            "request_id": f"e-{p['dev_id']}-{p['key_ver']}-{p['body']['event_id']}-{p['counter']}",
            "msg_key": p["msg_key"],
            "dev_id": p["dev_id"],
            "key_ver": p["key_ver"],
            "event_id": p["body"]["event_id"],
            "event_type": p["type"],
        }
        self.state.publish(DOWN_EVENT_ACK, request, dev=p["dev_id"])

    def send_command(self, dev_id: int) -> None:
        delivery_id = self.next_delivery
        self.next_delivery += 1
        text = f"Move to rally point {delivery_id}"
        seed_delivery(self.db_path, delivery_id, dev_id, delivery_id, text)
        request = {
            "schema": DOWN_COMMAND.schema,
            "request_id": f"d-{delivery_id}-a1",
            "delivery_id": delivery_id,
            "attempt": 1,
            "dev_id": dev_id,
            "key_ver": KEY_VER,
            "cmd_id": delivery_id,
            "text": text,
        }
        self.outbox.publish(DOWN_COMMAND, request, dev=dev_id)
        if self.link_up:
            self.rig.pump()

    # Radio ---------------------------------------------------------------------------------

    def transmit(self, tracker: FakeTracker, packet: bytes) -> None:
        self.captured.append(packet)
        if not self.link_up:
            self.lost.add(f"{tracker.dev_id}:{KEY_VER}:{int.from_bytes(packet[4:8], 'little')}")
            return
        self.rig.send(packet)

    def inject(self, data: bytes) -> None:
        self.injected += 1
        if self.link_up:
            self.rig.ingest.feed(data)
            self.rig.pump()

    def attack(self) -> None:
        g = self.rig.gateway
        match self.rng.randrange(5):
            case 0 if self.captured:  # replay a recorded packet
                self.replay(self.rng.choice(self.captured))
            case 1 if self.captured:  # tamper with a protected byte of a recorded packet
                index = self.rng.choice([0, 1, 2, 3, 4, 5, 6, 7, 10, 20, -1])
                self.inject(g.uplink(tamper.flip(self.rng.choice(self.captured), index)))
            case 2:  # a tracker that was never provisioned
                self.inject(g.uplink(tamper.unknown_sender(9, self.rng.randrange(1, 1000))))
            case 3:  # a forgery with another tracker's key
                self.inject(g.uplink(tamper.wrong_key(2, 3, self.rng.randrange(1, 10_000))))
            case _:  # line noise, ending at a delimiter
                self.inject(
                    tamper.garbage(self.rng.randrange(1, 300), self.rng.randrange(99)) + b"\0"
                )

    # Mission -------------------------------------------------------------------------------

    def run(self) -> None:
        rig = self.rig
        start = rig.clock.now
        fixes = {t.dev_id: 0 for t in self.trackers}
        while rig.clock.now - start < MISSION_MS:
            t_ms = rig.clock.now - start
            minute = t_ms // 60_000
            for i, tracker in enumerate(self.trackers):
                if (t_ms + i * 3000) % STATUS_MOVING_MS == 0:
                    fixes[tracker.dev_id] += 1
                    fix = Fix(
                        rig.clock.now // 1000 - 1,
                        405_000_000 + fixes[tracker.dev_id] * 100 * (i + 1),
                        -740_000_000,
                        140,
                    )
                    self.transmit(tracker, tracker.status(fix, moving=True))
            t2 = self.trackers[1]
            if t_ms == 5 * 60_000:
                self.transmit(t2, t2.sos())
            if t_ms % 4000 == 0:  # retries until the matching EVENT_ACK (rows S3, M12)
                for tracker in self.trackers:
                    for event in list(tracker.events.values()):
                        if not event.acked and event.attempt:
                            self.transmit(tracker, tracker.urgent_attempt(event.event_type))
            if t_ms == 6 * 60_000:
                rig.gateway.config.downlink_loss = 0.5
            if t_ms % (3 * 60_000) == 90_000:
                self.send_command(self.rng.choice([1, 2, 3]))
            if t_ms == 9 * 60_000:
                t3 = self.trackers[2]
                self.transmit(t3, t3.man_down())
            if self.rng.random() < 0.08:
                self.attack()
            if t_ms == 12 * 60_000:  # serial disconnect for 40 s
                self.link_up = False
                rig.ingest.link_down()
            if t_ms == 12 * 60_000 + 40_000:
                self.link_up = True
                rig.connect_link()
            if t_ms == 20 * 60_000:  # ingest restart
                rig.restart()
                rig.connect_link()
                self.replay_everything()
            if t_ms == 25 * 60_000:  # gateway reboot
                rig.ingest.feed(rig.gateway.restart(boot_id=0xFEEDF00D))
                rig.pump()
            rig.clock.advance(TICK_MS)
            if minute and t_ms % 5000 == 0:
                rig.ingest.expire_inflight()

    def replay(self, packet: bytes) -> None:
        """A recorded genuine packet sent again. One that never reached ingest the first time
        (the link was down) is new to ingest, so its first arrival is valid traffic."""
        if self.link_up:
            self.lost.discard(f"{packet[2]}:{KEY_VER}:{int.from_bytes(packet[4:8], 'little')}")
        self.inject(self.rig.gateway.uplink(packet))

    def replay_everything(self) -> None:
        for packet in list(self.captured):
            self.replay(packet)


def _genuine_keys(mission: Mission) -> set[str]:
    keys = {
        f"{t.dev_id}:{KEY_VER}:{counter}"
        for t in mission.trackers
        for counter in range(1, t.counter)
    }
    return keys - mission.lost


@pytest.mark.decision("0003")
@pytest.mark.decision("0009")
@pytest.mark.decision("0010")
@pytest.mark.decision("0011")
@pytest.mark.decision("0014")
@pytest.mark.parametrize("seed", [1, 2, 3])
def test_accelerated_mission_publishes_every_valid_message_once(
    linked: Rig, db_path: Path, seed: int
) -> None:
    mission = Mission(linked, db_path, seed)
    mission.run()

    uplinks = linked.published("fl/v1/up/#")
    keys = [m.payload["msg_key"] for m in uplinks]
    assert len(keys) == len(set(keys)), "a transmission was published twice"
    assert set(keys) == _genuine_keys(mission), "valid traffic missing or invalid traffic leaked"
    for message in [*uplinks, *linked.published("fl/v1/down/result/+")]:
        assert_valid(message)
        assert (message.qos, message.retain) == (1, False)

    # Attacks and replays were rejected for receive-step reasons only.
    reasons = {r["reason"] for r in linked.db.execute("SELECT DISTINCT reason FROM rejections")}
    assert reasons <= {
        "duplicate",
        "stale",
        "auth_failed",
        "sender_or_direction",
        "wrong_network",
        "unsupported_version",
        "unknown_type",
        "trailing_bytes",
        "truncated",
    }
    assert "duplicate" in reasons
    assert "auth_failed" in reasons

    # The SOS and the man-down were each recorded once and acknowledged on the tracker.
    t2, t3 = mission.trackers[1], mission.trackers[2]
    assert mission.events_recorded == 2
    assert t2.acked(MsgType.SOS)
    assert t3.acked(MsgType.MAN_DOWN)
    assert not any(t.rejected for t in mission.trackers), "a tracker dropped a valid downlink"
    shown = [m for t in mission.trackers for m in t.messages]
    assert len(shown) == len(set(shown))  # no command shown twice
    assert linked.ingest.stats.gateway_restarts == 1


def test_mission_rejections_are_logged_with_a_reason(linked: Rig, db_path: Path) -> None:
    mission = Mission(linked, db_path, seed=4)
    mission.run()
    rows: list[Any] = linked.db.execute(
        "SELECT reason, received_at_ms FROM rejections ORDER BY rejection_id"
    ).fetchall()
    assert rows, "the mission injected attacks"
    assert all(r["reason"] and r["received_at_ms"] for r in rows)
