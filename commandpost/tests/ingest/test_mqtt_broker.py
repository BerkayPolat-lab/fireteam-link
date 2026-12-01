"""Ingest on a real Mosquitto broker started from the committed configuration (plan Phase 5,
milestones 5 and 6): what a subscriber receives, and what the ACL refuses."""

import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from fireteam_link.bus import Message, decode_payload, encode_payload
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK
from fireteam_link.fake_tracker import FakeGateway, FakeTracker, Fix
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.protocol.constants import CommandAckResult
from fireteam_link.storage import connect, migrate
from tests.broker import Broker, run_broker
from tests.ingest.conftest import KEY_VER, assert_valid, keystore_json, seed_urgent_event

pytestmark = [pytest.mark.phase5]

FIX = Fix(1_794_787_195, 405_000_123, -740_000_456)


@pytest.fixture
def broker(tmp_path: Path) -> Iterator[Broker]:
    with run_broker(tmp_path) as b:
        yield b


def wait_until(condition: Callable[[], bool], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.01)


class Client:
    """A raw paho client logged in as one service user, recording what it receives."""

    def __init__(self, broker: Broker, service: str, subscribe: list[str]) -> None:
        self.received: list[mqtt.MQTTMessage] = []
        self.acks: dict[int, Any] = {}
        self._subscribed = threading.Event()
        self._client = mqtt.Client(
            CallbackAPIVersion.VERSION2, client_id=f"test-{service}", protocol=mqtt.MQTTv5
        )
        self._client.username_pw_set(*broker.credentials(service))
        self._client.on_message = lambda _c, _u, msg: self.received.append(msg)
        self._client.on_subscribe = lambda *_a: self._subscribed.set()
        self._client.on_publish = lambda _c, _u, mid, reason, _p: self.acks.__setitem__(mid, reason)
        self._client.connect(broker.host, broker.port)
        self._client.loop_start()
        if subscribe:
            self._client.subscribe([(t, 1) for t in subscribe])
            assert self._subscribed.wait(5)

    def publish(self, topic: str, payload: Any, expiry_s: int | None = None) -> int:
        props = Properties(PacketTypes.PUBLISH)  # type: ignore[no-untyped-call]
        if expiry_s is not None:
            props.MessageExpiryInterval = expiry_s
        info = self._client.publish(topic, encode_payload(payload), qos=1, properties=props)
        info.wait_for_publish(5)
        return info.mid

    def payloads(self) -> list[Any]:
        return [decode_payload(bytes(m.payload)) for m in self.received]

    def close(self) -> None:
        self._client.disconnect()
        self._client.loop_stop()


def _ingest_bus(broker: Broker) -> MqttBus:
    user, password = broker.credentials("ingest")
    bus = MqttBus("ingest", MqttSettings(broker.host, broker.port, user, password))
    return bus


def _connected(bus: MqttBus) -> bool:
    return bus._client.is_connected()


@pytest.mark.req("P5-R05")
@pytest.mark.decision("0014")
def test_subscribers_receive_valid_messages_with_the_decided_settings(
    broker: Broker, tmp_path: Path
) -> None:
    db_path = tmp_path / "fireteam.db"
    migrate(db_path)
    state = Client(broker, "state", ["fl/v1/up/status/+", "fl/v1/up/urgent/+"])
    outbox = Client(broker, "outbox", ["fl/v1/up/command-ack/+"])
    api = Client(broker, "api", ["fl/v1/svc/+/online", "fl/v1/notify/commit"])
    bus = _ingest_bus(broker)
    bus.start()
    wait_until(lambda: _connected(bus))
    db = connect(db_path, "ingest")
    to_gateway = bytearray()
    gateway = FakeGateway()
    tracker = gateway.add(FakeTracker(2, KEY_VER))
    ingest = Ingest(db, parse_keystore(keystore_json()), 1, bus, to_gateway.extend, lambda: 5)
    try:
        ingest.feed(gateway.hello())
        for packet in (
            tracker.status(FIX, moving=True),
            tracker.sos(),
            tracker.command_ack(9, CommandAckResult.ACCEPTED),
        ):
            ingest.feed(gateway.uplink(packet))
        wait_until(lambda: len(state.received) == 2 and len(outbox.received) == 1)

        messages = [*state.received, *outbox.received]
        assert [m.topic for m in messages] == [
            "fl/v1/up/status/2",
            "fl/v1/up/urgent/2",
            "fl/v1/up/command-ack/2",
        ]
        for m in messages:
            assert (m.qos, m.retain) == (1, False)
            payload = decode_payload(bytes(m.payload))
            assert_valid(Message(m.topic, payload, m.qos, m.retain))
            assert payload["received_at_ms"] == 5

        wait_until(lambda: any(p.get("service") == "ingest" for p in api.payloads()))
        presence = [m for m in api.received if m.topic == "fl/v1/svc/ingest/online"]
        assert decode_payload(bytes(presence[-1].payload))["online"] is True
        assert presence[-1].qos == 1
        hints = [p for p in api.payloads() if p["schema"] == "fl.notify.commit/1"]
        for hint in hints:
            assert_valid(Message("fl/v1/notify/commit", hint, 0, False))

        bus.stop()
        late = Client(broker, "api", ["fl/v1/svc/+/online"])  # retained presence after stop
        wait_until(lambda: bool(late.received))
        assert late.received[-1].retain
        assert decode_payload(bytes(late.received[-1].payload))["online"] is False
        late.close()
    finally:
        db.close()
        for c in (state, outbox, api):
            c.close()


@pytest.mark.req("P5-R06")
@pytest.mark.decision("0014")
def test_broker_refuses_downlink_requests_from_unauthorized_services(
    broker: Broker, tmp_path: Path
) -> None:
    db_path = tmp_path / "fireteam.db"
    migrate(db_path)
    bus = _ingest_bus(broker)
    db = connect(db_path, "ingest")
    to_gateway = bytearray()
    gateway = FakeGateway()
    ingest = Ingest(db, parse_keystore(keystore_json()), 1, bus, to_gateway.extend, lambda: 5)
    received: list[Message] = []
    bus.subscribe(DOWN_EVENT_ACK, received.append)
    bus.subscribe(DOWN_COMMAND, received.append)
    bus.start()
    wait_until(lambda: _connected(bus))
    time.sleep(0.2)  # subscriptions settle
    ingest.feed(gateway.hello())
    seed_urgent_event(db_path, 2, 17, "SOS")
    request = {
        "schema": "fl.down.event-ack/1",
        "request_id": "e-2-3-17-1",
        "msg_key": "2:3:1",
        "dev_id": 2,
        "key_ver": KEY_VER,
        "event_id": 17,
        "event_type": "SOS",
    }
    api = Client(broker, "api", [])
    outbox = Client(broker, "outbox", [])
    state = Client(broker, "state", [])
    try:
        api.publish("fl/v1/down/event-ack/2", request)  # ACL: api may not
        outbox.publish("fl/v1/down/event-ack/2", request)  # ACL: only state may
        state.publish("fl/v1/down/event-ack/2", request, expiry_s=10)  # allowed
        wait_until(lambda: len(received) >= 1)
        time.sleep(0.3)  # give refused messages time to (not) arrive

        assert len(received) == 1
        assert received[0].expiry_s is not None
        assert received[0].expiry_s <= 10
        ingest.on_event_ack_request(received[0])
        assert len(gateway.feed(bytes(to_gateway))) > 0  # a TX_RESULT for the one EVENT_ACK
        assert len(gateway.received_tx) == 1
    finally:
        bus.stop()
        db.close()
        for c in (api, outbox, state):
            c.close()
