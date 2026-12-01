"""Phase 8 broker ACL, QoS, retained presence and persistent-session expiry."""

import json
import threading
import time
from functools import partial
from pathlib import Path
from typing import Any

import paho.mqtt.client as mqtt
import pytest
from paho.mqtt.enums import CallbackAPIVersion
from paho.mqtt.packettypes import PacketTypes
from paho.mqtt.properties import Properties

from fireteam_link.bus.topics import SVC_ONLINE, TOPICS
from tests.api.conftest import REPO
from tests.broker import run_broker
from tests.ingest.test_mqtt_broker import Client, wait_until

pytestmark = [pytest.mark.phase8, pytest.mark.req("P8-R01"), pytest.mark.decision("0014")]
SERVICES = ("ingest", "state", "outbox", "api")


def acknowledged(client: Client, mid: int) -> bool:
    return mid in client.acks


def received(client: Client, baseline: int) -> bool:
    return len(client.received) > baseline


def example(schema: str) -> dict[str, Any]:
    folder = REPO / "protocol/mqtt/examples/valid" / schema.replace("/", ".v")
    value: dict[str, Any] = json.loads(sorted(folder.glob("*.json"))[0].read_text())
    return value


def test_every_topic_obeys_committed_broker_publish_and_read_acl(tmp_path: Path) -> None:
    with run_broker(tmp_path) as broker:
        clients = {s: Client(broker, s, [t.filter for t in TOPICS]) for s in SERVICES}
        try:
            for spec in TOPICS:
                publisher = sorted(spec.publishers)[0]
                payload = example(spec.schema)
                if spec is SVC_ONLINE:
                    payload["service"] = publisher
                topic = spec.topic(dev=payload.get("dev_id", 1), service=publisher)
                baseline = {s: len(c.received) for s, c in clients.items()}
                mid = (
                    clients[publisher]._client.publish(topic, json.dumps(payload), qos=spec.qos).mid
                )
                wait_until(partial(acknowledged, clients[publisher], mid))
                assert not clients[publisher].acks[mid].is_failure
                for service in spec.subscribers:
                    wait_until(partial(received, clients[service], baseline[service]))
                for service, client in clients.items():
                    if service in spec.subscribers:
                        delivered = client.received[baseline[service] :]
                        assert len(delivered) == 1
                        assert delivered[0].topic == topic
                        assert delivered[0].qos == spec.qos
                        assert not delivered[0].retain
                    else:
                        assert len(client.received) == baseline[service]
                for forbidden in set(SERVICES) - spec.publishers:
                    denied = clients[forbidden].publish(topic, payload)
                    wait_until(partial(acknowledged, clients[forbidden], denied))
                    assert clients[forbidden].acks[denied].is_failure
        finally:
            for client in clients.values():
                client.close()


def test_only_presence_is_retained_by_production_bus(tmp_path: Path) -> None:
    from fireteam_link.bus.mqtt import MqttBus, MqttSettings
    from fireteam_link.bus.topics import NOTIFY_COMMIT

    with run_broker(tmp_path) as broker:
        user, password = broker.credentials("ingest")
        bus = MqttBus("ingest", MqttSettings(broker.host, broker.port, user, password))
        bus.start()
        wait_until(bus._client.is_connected)
        try:
            bus.publish(
                NOTIFY_COMMIT, {"schema": NOTIFY_COMMIT.schema, "service": "ingest", "seq": 1}
            )
            reader = Client(broker, "api", [SVC_ONLINE.filter, NOTIFY_COMMIT.filter])
            try:
                wait_until(lambda: bool(reader.received))
                assert all(m.topic.startswith("fl/v1/svc/") and m.retain for m in reader.received)
                assert reader.payloads()[0]["online"] is True
            finally:
                reader.close()
        finally:
            bus.stop()
        offline = Client(broker, "api", [SVC_ONLINE.filter])
        try:
            wait_until(lambda: bool(offline.received))
            assert offline.payloads()[0]["online"] is False
            assert offline.received[0].retain
        finally:
            offline.close()


def test_expired_qos_one_message_is_not_replayed_from_persistent_session(tmp_path: Path) -> None:
    with run_broker(tmp_path) as broker:
        subscribed, connected = threading.Event(), threading.Event()
        values: list[dict[str, Any]] = []

        def new_subscriber() -> mqtt.Client:
            client = mqtt.Client(
                CallbackAPIVersion.VERSION2, client_id="phase8-state-expiry", protocol=mqtt.MQTTv5
            )
            client.username_pw_set(*broker.credentials("state"))
            client.on_connect = lambda *_args: connected.set()
            client.on_subscribe = lambda *_args: subscribed.set()
            client.on_message = lambda _c, _u, message: values.append(json.loads(message.payload))
            return client

        subscriber = new_subscriber()
        props = Properties(PacketTypes.CONNECT)  # type: ignore[no-untyped-call]
        props.SessionExpiryInterval = 60
        subscriber.connect(broker.host, broker.port, clean_start=False, properties=props)
        subscriber.loop_start()
        assert connected.wait(5)
        subscriber.subscribe("fl/v1/up/status/+", qos=1)
        assert subscribed.wait(5)
        subscriber.disconnect()
        subscriber.loop_stop()
        publisher = Client(broker, "ingest", [])
        try:
            payload = example("fl.up.status/1")
            publisher.publish("fl/v1/up/status/1", payload, expiry_s=1)
            kept = {**payload, "counter": payload["counter"] + 1}
            publisher.publish("fl/v1/up/status/1", kept, expiry_s=30)
            time.sleep(
                2
            )  # Real MQTT expiry is broker wall time, independent of the fake service clock.
            connected.clear()
            subscriber = new_subscriber()
            subscriber.connect(broker.host, broker.port, clean_start=False, properties=props)
            subscriber.loop_start()
            assert connected.wait(5)
            wait_until(lambda: bool(values))
            assert values == [kept]
        finally:
            subscriber.disconnect()
            subscriber.loop_stop()
            publisher.close()
