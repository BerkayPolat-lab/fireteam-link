"""Phase 6 gate, full-phase integration (plan Phase 6 gate, item 2).

The mission of the full-phase test runs through fake-tracker, the fake gateway's serial framing,
the Phase 5 ingest, and a real Mosquitto broker started from the committed configuration and
ACL. Each service has its own MQTT client; as in the services, one worker thread (here the
test's) runs every state and ingest operation, in the order the broker delivers them. Its alert
log and acknowledgment requests must equal the golden file of the isolated run, and its stored
state must equal the isolated run's.
"""

import queue
import random
import time
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.api.core import ApiStore
from fireteam_link.api.models import GeofenceIn
from fireteam_link.bus import Message
from fireteam_link.bus.base import Payload
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import (
    DOWN_EVENT_ACK,
    NOTIFY_GEOFENCES,
    UP_STATUS,
    UP_URGENT,
    TopicSpec,
)
from fireteam_link.fake_tracker import FakeGateway, tamper
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.state.core import State
from fireteam_link.storage import connect, migrate
from tests.broker import Broker, run_broker
from tests.ingest.conftest import Clock, assert_valid, keystore_json
from tests.state.harness import START_MS, state_tables
from tests.state.mission import Mission, alert_log
from tests.state.test_mission import GOLDEN, golden_text, run_mission

pytestmark = [
    pytest.mark.phase6,
    pytest.mark.req("P6-G2"),
    pytest.mark.req("P6-R09"),
    pytest.mark.decision("0014"),
]

WAIT_S = 10.0


class CountingBus:
    """The state service's MQTT client, counting its acknowledgment requests."""

    def __init__(self, bus: MqttBus) -> None:
        self.bus = bus
        self.service = bus.service
        self.ack_requests = 0

    def publish(
        self,
        spec: TopicSpec,
        payload: Payload,
        *,
        response_topic: str | None = None,
        correlation: bytes | None = None,
        **parts: object,
    ) -> None:
        if spec is DOWN_EVENT_ACK:
            self.ack_requests += 1
        self.bus.publish(
            spec, payload, response_topic=response_topic, correlation=correlation, **parts
        )

    def subscribe(self, spec: TopicSpec, handler: Any) -> None:
        self.bus.subscribe(spec, handler)


class BrokerDriver:
    def __init__(self, broker: Broker, db_path: Path) -> None:
        self.clock = Clock(START_MS)
        self.db_path = db_path
        self.buses: list[MqttBus] = []
        self.state_inbox: queue.Queue[Message] = queue.Queue()
        self.ingest_inbox: queue.Queue[Message] = queue.Queue()
        self.acks: list[list[Any]] = []
        self.captured: list[bytes] = []

        ingest_bus, state_bus, self.api_bus = (
            self._bus(broker, s) for s in ("ingest", "state", "api")
        )
        ingest_bus.subscribe(DOWN_EVENT_ACK, self.ingest_inbox.put)
        for spec in (UP_STATUS, UP_URGENT, NOTIFY_GEOFENCES):
            state_bus.subscribe(spec, self.state_inbox.put)
        self.ingest_db = connect(db_path, "ingest")
        self.state_db = connect(db_path, "state")
        self.api_db = connect(db_path, "api")
        self.to_gateway = bytearray()
        self.gateway = FakeGateway()
        self.ingest = Ingest(
            self.ingest_db,
            parse_keystore(keystore_json()),
            1,
            ingest_bus,
            self.to_gateway.extend,
            self.clock,
        )
        self.state_bus = CountingBus(state_bus)
        self.state = State(self.state_db, self.state_bus, self.clock)
        self.api = ApiStore(self.api_db, self.clock)
        for bus in self.buses:
            bus.start()
        self._handshake()
        self.ingest.link_up()
        self._pump()
        assert self.ingest.gateway_ready

    def _bus(self, broker: Broker, service: str) -> MqttBus:
        user, password = broker.credentials(service)
        bus = MqttBus(service, MqttSettings(broker.host, broker.port, user, password))
        self.buses.append(bus)
        return bus

    def _handshake(self) -> None:
        """Waits until every subscription is live: a probe on the last topic each client
        subscribed to arrives (the broker applies one client's subscriptions in order)."""
        deadline = time.monotonic() + WAIT_S
        probe = {"schema": NOTIFY_GEOFENCES.schema, "geofence_id": 1, "version": 1, "op": "upsert"}
        ack = {
            "schema": DOWN_EVENT_ACK.schema,
            "request_id": "probe",
            "msg_key": "1:3:1",
            "dev_id": 1,
            "key_ver": 3,
            "event_id": 1,
            "event_type": "SOS",
        }
        probes: list[tuple[queue.Queue[Message], Callable[[], None]]] = [
            (self.state_inbox, lambda: self.api_bus.publish(NOTIFY_GEOFENCES, probe)),
            (self.ingest_inbox, lambda: self.state_bus.bus.publish(DOWN_EVENT_ACK, ack, dev=1)),
        ]
        for inbox, publish in probes:
            while True:
                if all(b._client.is_connected() for b in self.buses):
                    publish()
                try:
                    inbox.get(timeout=0.2)
                    break
                except queue.Empty:
                    assert time.monotonic() < deadline, "the broker subscriptions never settled"
            time.sleep(0.3)  # duplicate probes arrive and are dropped
            while not inbox.empty():
                inbox.get_nowait()

    def close(self) -> None:
        for bus in self.buses:
            bus.stop()
        for db in (self.ingest_db, self.state_db, self.api_db):
            db.close()

    # Serial link and bus ---------------------------------------------------------------------

    def _pump(self) -> None:
        for _ in range(100):
            if not self.to_gateway and not self.gateway.replies:
                return
            data = bytes(self.to_gateway)
            self.to_gateway.clear()
            answer = self.gateway.feed(data)
            for reply in self.gateway.take_replies():
                answer += self.gateway.uplink(reply)
            self.ingest.feed(answer)
        raise AssertionError("the link did not settle")

    def _accepted(self) -> int:
        return sum(self.ingest.stats.accepted.values())

    def _state_receives(self, count: int) -> None:
        """Runs the state service on each message the broker delivers, as its worker does."""
        for _ in range(count):
            message = self.state_inbox.get(timeout=WAIT_S)
            assert_valid(message)
            if message.topic == NOTIFY_GEOFENCES.topic():
                self.state.geofences()
                continue
            requests = self.state_bus.ack_requests
            self.state.uplink(message)
            for _ in range(self.state_bus.ack_requests - requests):
                request = self.ingest_inbox.get(timeout=WAIT_S)
                assert_valid(request)
                p = request.payload
                self.acks.append(
                    [self.clock() - START_MS, p["msg_key"], p["event_type"], p["event_id"]]
                )
                self.ingest.on_event_ack_request(request)
                self._pump()

    # Driver ----------------------------------------------------------------------------------

    def now(self, t_s: int) -> None:
        self.clock.now = START_MS + t_s * 1000

    def transmit(self, packet: bytes, relay: int | None) -> None:
        before = self._accepted()
        self.ingest.feed(self.gateway.uplink(packet, relayed_by=relay))
        self._pump()
        assert self._accepted() == before + 1, "a genuine transmission was rejected"
        self.captured.append(packet)
        self._state_receives(1)

    def inject_invalid(self, rng: random.Random) -> None:
        """A replayed, altered, unknown, or forged packet; ingest rejects it and publishes
        nothing (the isolated run injects the bus messages these would have become)."""
        before = self._accepted()
        choice = rng.randrange(4)
        if choice == 0 and self.captured:
            packet = rng.choice(self.captured)
        elif choice == 1 and self.captured:
            packet = tamper.flip(rng.choice(self.captured), rng.choice([0, 4, 12, -1]))
        elif choice == 2:
            packet = tamper.unknown_sender(9, rng.randrange(1, 1000))
        else:
            packet = tamper.wrong_key(rng.choice([1, 2, 3]), 253, rng.randrange(1, 10_000))
        self.ingest.feed(self.gateway.uplink(packet))
        self._pump()
        assert self._accepted() == before, "ingest accepted an invalid packet"

    def fence(self, ring: list[tuple[float, float]], ident: int | None, name: str) -> int:
        body = GeofenceIn.model_validate(
            {"name": name, "polygon": {"type": "Polygon", "coordinates": [[list(c) for c in ring]]}}
        )
        value, _ = self.api.fence(body, ident)
        self._notify(value["geofence_id"], value["version"], "upsert")
        return int(value["geofence_id"])

    def delete_fence(self, ident: int) -> None:
        self.api.fence(None, ident)
        version = self.api_db.execute(
            "SELECT version FROM geofences WHERE geofence_id = ?", (ident,)
        ).fetchone()[0]
        self._notify(ident, version, "delete")

    def _notify(self, ident: int, version: int, op: str) -> None:
        self.api_bus.publish(
            NOTIFY_GEOFENCES,
            {"schema": NOTIFY_GEOFENCES.schema, "geofence_id": ident, "version": version, "op": op},
        )
        self._state_receives(1)

    def tick(self) -> None:
        self.state.tick()

    def restart(self, crash: bool) -> None:  # pragma: no cover - the integration run has none
        raise NotImplementedError


@pytest.fixture
def broker(tmp_path: Path) -> Iterator[Broker]:
    with run_broker(tmp_path) as b:
        yield b


def test_mission_through_fake_tracker_ingest_and_the_real_broker_gives_the_same_result(
    broker: Broker, tmp_path: Path
) -> None:
    db_path = tmp_path / "fireteam.db"
    migrate(db_path)
    driver = BrokerDriver(broker, db_path)
    try:
        Mission(driver).run()
        time.sleep(0.2)
        assert driver.state_inbox.empty(), "no message the mission did not expect"
        assert driver.ingest_inbox.empty()
        outcome = {"alerts": alert_log(driver.state_db), "event_ack_requests": driver.acks}
        tables = state_tables(driver.state_db, changes=False)
        rejected = dict(driver.ingest.stats.rejected)
    finally:
        driver.close()

    assert golden_text(outcome) == GOLDEN.read_text()
    isolated = run_mission(tmp_path / "isolated.db")
    with closing(connect(tmp_path / "isolated.db", "state")) as db:
        assert tables == state_tables(db, changes=False)
    assert isolated["alerts"] == outcome["alerts"]
    assert {"duplicate", "auth_failed", "sender_or_direction"} <= set(rejected)
