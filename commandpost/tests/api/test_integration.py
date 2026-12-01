"""Available-service gate: API, outbox, ingest, Mosquitto and fake serial trackers.

The state-engine part of the full Phase 8 gate remains a Phase 6 dependency. The state
subscriber here records geofence notifications; it does not pretend to implement that engine.
"""

import asyncio
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi.testclient import TestClient

from fireteam_link.api.app import ApiConfig, Runtime, create_app
from fireteam_link.api.auth import Credential
from fireteam_link.bus import Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_COMMAND, NOTIFY_GEOFENCES
from fireteam_link.fake_tracker import FakeGateway, FakeTracker
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.outbox.service import OutboxConfig, OutboxService
from fireteam_link.protocol.live_sync import ApplyResult, ChangeMessage, Store, apply_change
from fireteam_link.storage import connect, migrate
from tests.api.conftest import HEADERS, ORIGIN, PASSPHRASE, Clock, validate
from tests.api.test_http import FENCE
from tests.api.test_live import receive
from tests.broker import Broker, run_broker
from tests.ingest.conftest import KEY_VER, keystore_json

pytestmark = [
    pytest.mark.phase8,
    pytest.mark.req("P8-R04"),
    pytest.mark.req("P8-R05"),
    pytest.mark.decision("0013"),
    pytest.mark.decision("0014"),
]


def mqtt_bus(
    broker: Broker, service: str, loop: asyncio.AbstractEventLoop | None = None
) -> MqttBus:
    user, password = broker.credentials(service)
    return MqttBus(service, MqttSettings(broker.host, broker.port, user, password), loop)


def ready_on_subscribe(bus: MqttBus, count: int) -> threading.Event:
    ready = threading.Event()
    seen = 0

    def subscribed(*_args: Any) -> None:
        nonlocal seen
        seen += 1
        if seen == count:
            ready.set()

    bus._client.on_subscribe = subscribed
    return ready


@dataclass
class Services:
    outbox: OutboxService
    stop: asyncio.Event
    task: asyncio.Task[None]
    ingest_bus: MqttBus
    state_bus: MqttBus
    ingest: Ingest
    trackers: list[FakeTracker]
    fences: list[Message]
    ready: list[threading.Event]

    async def close(self) -> None:
        self.stop.set()
        await self.task
        await asyncio.to_thread(self.ingest_bus.stop)
        await asyncio.to_thread(self.state_bus.stop)
        self.ingest.db.close()


async def start_services(runtime: Runtime, broker: Broker, path: Path, clock: Clock) -> Services:
    ingest_bus, state_bus, outbox_bus = [
        mqtt_bus(broker, s, runtime.loop) for s in ("ingest", "state", "outbox")
    ]
    ready = [
        ready_on_subscribe(ingest_bus, 1),
        ready_on_subscribe(state_bus, 1),
        ready_on_subscribe(outbox_bus, 3),
    ]
    gateway = FakeGateway()
    trackers = [
        gateway.add(FakeTracker(1, KEY_VER)),
        gateway.add(FakeTracker(2, KEY_VER), via_relay=1),
    ]
    outgoing = bytearray()
    ingest = Ingest(
        connect(path, "ingest"),
        parse_keystore(keystore_json()),
        1,
        ingest_bus,
        outgoing.extend,
        clock,
    )

    def command(message: Message) -> None:
        ingest.on_command_request(message)
        for _ in range(20):
            if not outgoing and not gateway.replies:
                return
            data = bytes(outgoing)
            outgoing.clear()
            answer = gateway.feed(data)
            for reply in gateway.take_replies():
                answer += gateway.uplink(reply)
            ingest.feed(answer)
        raise AssertionError("fake serial link failed to settle")

    fences: list[Message] = []
    ingest_bus.subscribe(DOWN_COMMAND, command)
    state_bus.subscribe(NOTIFY_GEOFENCES, fences.append)
    ingest.feed(gateway.hello())
    outbox = OutboxService(OutboxConfig(path, tick_s=0.01), runtime.loop, outbox_bus, clock)
    stop = asyncio.Event()
    ingest_bus.start()
    state_bus.start()
    task = asyncio.create_task(outbox.run(stop))
    return Services(outbox, stop, task, ingest_bus, state_bus, ingest, trackers, fences, ready)


def test_http_live_stream_and_fake_trackers_round_trip_over_mosquitto(
    tmp_path: Path, credential: Credential
) -> None:
    broker_dir = tmp_path / "broker"
    broker_dir.mkdir()
    with run_broker(broker_dir) as broker:
        path = tmp_path / "integration.db"
        migrate(path)
        clock = Clock()
        api_bus = mqtt_bus(broker, "api")
        ready = ready_on_subscribe(api_bus, 3)
        config = ApiConfig(path, credential, (ORIGIN,), poll_s=0.02, heartbeat_s=0.1)
        app = create_app(config, api_bus, clock)
        with TestClient(app) as client:
            runtime = cast(Runtime, app.state.runtime)
            services = asyncio.run_coroutine_threadsafe(
                start_services(runtime, broker, path, clock), runtime.loop
            ).result(5)
            try:
                assert ready.wait(5)
                assert all(event.wait(5) for event in services.ready)
                assert (
                    client.post(
                        "/api/v1/session", json={"passphrase": PASSPHRASE}, headers=HEADERS
                    ).status_code
                    == 204
                )
                snapshot = client.get("/api/v1/snapshot").json()
                store = Store(snapshot["seq"], {})
                for index in range(3):
                    with client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
                        ws.send_json({"type": "subscribe", "after_seq": store.seq})
                        if index == 0:
                            response = client.post("/api/v1/geofences", json=FENCE, headers=HEADERS)
                            assert response.status_code == 201
                        else:
                            response = client.put(
                                "/api/v1/geofences/1",
                                json={**FENCE, "name": f"Course fence {index}"},
                                headers=HEADERS,
                            )
                            assert response.status_code == 200
                        message = {
                            "client_ref": f"course-integration-{index:04d}",
                            "text": f"Course message {index}",
                            "recipients": [1, 2],
                        }
                        result = client.post("/api/v1/messages", json=message, headers=HEADERS)
                        assert result.status_code == 201
                        clock.now += 1000
                        deadline = time.monotonic() + 5
                        while True:
                            history = client.get("/api/v1/messages").json()
                            if all(
                                d["status"] == "acknowledged"
                                for m in history["messages"]
                                for d in m["deliveries"]
                            ):
                                break
                            assert time.monotonic() < deadline
                            time.sleep(0.01)
                        current = client.get("/api/v1/snapshot").json()
                        validate("Snapshot", current)
                        while store.seq < current["seq"]:
                            frame = receive(ws, "change")
                            outcome = apply_change(
                                store,
                                ChangeMessage(
                                    frame["seq"],
                                    frame["entity"],
                                    frame["key"],
                                    frame["op"],
                                    frame["data"],
                                ),
                            )
                            assert outcome is ApplyResult.APPLIED
                        assert store.entities["message"] == {
                            str(m["message_id"]): m for m in current["messages"]
                        }
                        assert store.entities["geofence"] == {
                            str(f["geofence_id"]): f for f in current["geofences"]
                        }
                assert [tracker.messages for tracker in services.trackers] == [
                    [f"Course message {i}" for i in range(3)]
                ] * 2
                assert [m.payload["version"] for m in services.fences] == [1, 2, 3]
            finally:
                asyncio.run_coroutine_threadsafe(services.close(), runtime.loop).result(10)
