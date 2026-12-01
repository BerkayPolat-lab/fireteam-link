"""Loss/restart gate over fake serial and both the bus double and real Mosquitto."""

import asyncio
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import MemoryBroker, Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import (
    DOWN_COMMAND,
    DOWN_RESULT,
    RPC_OUTBOX_SUBMIT,
    RPC_REPLY_API,
    UP_COMMAND_ACK,
)
from fireteam_link.fake_tracker import FakeGateway
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import parse_keystore
from fireteam_link.outbox.core import Outbox
from fireteam_link.outbox.service import OutboxConfig, OutboxService
from fireteam_link.storage import connect, migrate
from tests.broker import Broker, run_broker
from tests.ingest.conftest import Clock, Rig, assert_valid, keystore_json

pytestmark = [pytest.mark.phase7, pytest.mark.req("P7-G1"), pytest.mark.decision("0043")]


@pytest.fixture
def link(tmp_path: Path) -> Iterator[Rig]:
    path = tmp_path / "integration.db"
    migrate(path)
    rig = Rig(
        connect(path, "ingest"),
        path,
        MemoryBroker(),
        Clock(),
        FakeGateway(),
        parse_keystore(keystore_json()),
    )
    yield rig
    rig.db.close()


class Mission:
    """Two online trackers and one offline, with repeatable ACK loss on each online tracker."""

    def __init__(self, link: Rig, loss: int) -> None:
        self.link, self.loss = link, loss
        self.trackers = [link.tracker(1), link.tracker(2, via_relay=1)]
        self.box_db = connect(link.db_path, "outbox")
        self.box = Outbox(self.box_db, link.broker.client("outbox"), link.clock, lambda: 2**31)
        self.ack_copies: dict[int, int] = {}
        self.acks: list[Message] = []
        self.requests: list[Message] = []

    def ack(self, message: Message) -> None:
        assert_valid(message)
        dev = int(message.payload["dev_id"])
        self.ack_copies[dev] = self.ack_copies.get(dev, 0) + 1
        self.acks.append(message)
        if self.loss == 100 or (self.loss == 50 and self.ack_copies[dev] % 2 == 1):
            return
        self.box.on_ack(message)

    def command(self, message: Message) -> None:
        assert_valid(message)
        self.requests.append(message)
        self.link.ingest.on_command_request(message)
        self.link.pump()

    def restart(self) -> None:
        before = self.rows()
        self.box_db.close()
        self.box_db = connect(self.link.db_path, "outbox")
        self.box = Outbox(self.box_db, self.box.bus, self.link.clock, lambda: 2**31)
        assert self.rows() == before

    def rows(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self.box_db.execute("SELECT * FROM deliveries ORDER BY dev_id")]

    def advance(self) -> None:
        due = self.box_db.execute("SELECT min(next_attempt_at_ms) FROM deliveries").fetchone()[0]
        assert due is not None
        self.link.clock.now = int(due)
        self.box.tick()

    def check(self) -> None:
        expected = (
            ["unconfirmed"] * 3 if self.loss == 100 else ["acknowledged"] * 2 + ["unconfirmed"]
        )
        assert [d["status"] for d in self.rows()] == expected
        expected_attempts = 8 if self.loss == 100 else 2 if self.loss == 50 else 1
        assert [d["attempts"] for d in self.rows()] == [expected_attempts, expected_attempts, 8]
        assert [t.messages for t in self.trackers] == [["Check in"], ["Check in"]]
        requests = [m.payload for m in self.requests]
        assert len({p["request_id"] for p in requests}) == len(requests)
        # The real ingest authenticated each ACK and assigned fresh counters to all attempts.
        assert len({m.payload["msg_key"] for m in self.acks}) == len(self.acks)
        assert self.link.ingest.stats.accepted["COMMAND_ACK"] == len(self.acks)
        attempts = self.box_db.execute("SELECT * FROM delivery_attempts").fetchall()
        assert len(attempts) == len(requests)
        assert all(a["outcome"] == "sent" for a in attempts)
        assert (
            len({r["downlink_counter"] for r in attempts if r["delivery_id"] == 1})
            == expected_attempts
        )
        for m in self.link.broker.published:
            assert_valid(m)


@pytest.mark.parametrize("loss", [0, 50, 100])
def test_ack_loss_offline_tracker_and_restart_over_fake_serial(link: Rig, loss: int) -> None:
    mission = Mission(link, loss)
    bus = mission.box.bus
    bus.subscribe(UP_COMMAND_ACK, mission.ack)
    bus.subscribe(DOWN_RESULT, lambda m: mission.box.on_result(m))
    # Replace Rig's original subscription so every command passes through the capture.
    link.broker._subs = [s for s in link.broker._subs if s[1] != DOWN_COMMAND.filter]
    link.broker.client("ingest").subscribe(DOWN_COMMAND, mission.command)
    link.connect_link()
    try:
        mission.box.submit("course-mission-0001", "Check in", [1, 2, 3])
        for step in range(40):
            if all(d["next_attempt_at_ms"] is None for d in mission.rows()):
                break
            if step == 4:
                mission.restart()
            mission.advance()
        mission.check()
    finally:
        mission.box_db.close()


async def start_bus(bus: MqttBus, subscriptions: int) -> None:
    loop = asyncio.get_running_loop()
    subscribed = asyncio.Event()
    count = 0

    def on_subscribe(*_args: Any) -> None:
        nonlocal count
        count += 1
        if count == subscriptions:
            loop.call_soon_threadsafe(subscribed.set)

    bus._client.on_subscribe = on_subscribe
    bus.start()
    await asyncio.wait_for(subscribed.wait(), 5)


def mqtt_bus(broker: Broker, service: str) -> MqttBus:
    user, password = broker.credentials(service)
    return MqttBus(
        service, MqttSettings(broker.host, broker.port, user, password), asyncio.get_running_loop()
    )


async def settle(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():  # noqa: ASYNC110 - bounded polling of cross-service SQLite state
            await asyncio.sleep(0.005)


@pytest.mark.parametrize("loss", [0, 50, 100])
async def test_same_mission_through_real_broker(link: Rig, tmp_path: Path, loss: int) -> None:
    folder = tmp_path / "broker"
    folder.mkdir()
    with run_broker(folder) as broker:
        mission = Mission(link, loss)
        ingest_bus, outbox_bus, api_bus = [mqtt_bus(broker, s) for s in ("ingest", "outbox", "api")]
        link.ingest = Ingest(
            link.db, link.keystore, 1, ingest_bus, link.to_gateway.extend, link.clock
        )
        mission.box.bus = outbox_bus
        received: list[Message] = []
        ingest_bus.subscribe(DOWN_COMMAND, mission.command)
        outbox_bus.subscribe(UP_COMMAND_ACK, mission.ack)
        outbox_bus.subscribe(DOWN_RESULT, lambda m: mission.box.on_result(m))
        outbox_bus.subscribe(RPC_OUTBOX_SUBMIT, lambda m: mission.box.on_submit(m))
        api_bus.subscribe(RPC_REPLY_API, received.append)
        try:
            await start_bus(ingest_bus, 1)
            await start_bus(outbox_bus, 3)
            await start_bus(api_bus, 1)
            link.connect_link()
            api_bus.publish(
                RPC_OUTBOX_SUBMIT,
                {
                    "schema": RPC_OUTBOX_SUBMIT.schema,
                    "client_ref": "course-mission-0001",
                    "text": "Check in",
                    "recipients": [1, 2, 3],
                },
                response_topic=RPC_REPLY_API.topic(),
                correlation=b"mission",
            )
            await settle(lambda: len(received) == 1)
            assert received[0].correlation == b"mission"
            assert_valid(received[0])
            for step in range(40):
                if all(d["next_attempt_at_ms"] is None for d in mission.rows()):
                    break
                if step == 4:
                    mission.restart()
                mission.advance()
                count = int(
                    mission.box_db.execute("SELECT count(*) FROM delivery_attempts").fetchone()[0]
                )

                def requests_done(expected: int = count) -> bool:
                    return len(mission.requests) == expected

                await settle(requests_done)
                await settle(
                    lambda: (
                        mission.box_db.execute(
                            "SELECT count(*) FROM delivery_attempts WHERE completed_at_ms IS NULL"
                        ).fetchone()[0]
                        == 0
                    )
                )
                # Every online transmission produces an ACK, even when the mission drops it.
                expected_acks = sum(1 for m in mission.requests if m.payload["dev_id"] in (1, 2))

                def acks_done(expected: int = expected_acks) -> bool:
                    return len(mission.acks) == expected

                await settle(acks_done)
            mission.check()
        finally:
            for bus in (api_bus, outbox_bus, ingest_bus):
                bus.stop()
            mission.box_db.close()


@pytest.mark.req("P7-G3")
@pytest.mark.decision("0015")
def test_change_rows_match_live_api_display_contract(link: Rig) -> None:
    import yaml
    from jsonschema import Draft202012Validator

    mission = Mission(link, 0)
    try:
        mission.box.submit("course-mission-0001", "Check in", [1, 2, 3])
        mission.box.tick()
        path = Path(__file__).resolve().parents[3] / "protocol/api/openapi.yaml"
        schemas = yaml.safe_load(path.read_text())["components"]["schemas"]
        for row in mission.box_db.execute(
            "SELECT * FROM changes WHERE entity IN ('message', 'delivery')"
        ):
            name = "Message" if row["entity"] == "message" else "Delivery"
            document = {"$ref": f"#/components/schemas/{name}", "components": {"schemas": schemas}}
            Draft202012Validator(document).validate(json.loads(row["data"]))
    finally:
        mission.box_db.close()


@pytest.mark.req("P7-R06")
async def test_service_process_wiring_round_trips_a_command_over_mqtt(
    link: Rig, tmp_path: Path
) -> None:
    folder = tmp_path / "service-broker"
    folder.mkdir()
    with run_broker(folder) as broker:
        loop = asyncio.get_running_loop()
        ingest_bus, outbox_bus, api_bus = [mqtt_bus(broker, s) for s in ("ingest", "outbox", "api")]
        tracker = link.tracker(1)
        link.ingest = Ingest(
            link.db, link.keystore, 1, ingest_bus, link.to_gateway.extend, link.clock
        )
        commands: list[Message] = []
        replies: list[Message] = []

        def command(message: Message) -> None:
            commands.append(message)
            link.ingest.on_command_request(message)
            link.pump()

        ingest_bus.subscribe(DOWN_COMMAND, command)
        api_bus.subscribe(RPC_REPLY_API, replies.append)
        service = OutboxService(
            OutboxConfig(link.db_path, tick_s=0.01), loop, outbox_bus, link.clock
        )
        subscribed, stop = asyncio.Event(), asyncio.Event()
        subscriptions = 0

        def on_subscribe(*_args: Any) -> None:
            nonlocal subscriptions
            subscriptions += 1
            if subscriptions == 3:
                loop.call_soon_threadsafe(subscribed.set)

        outbox_bus._client.on_subscribe = on_subscribe
        task: asyncio.Task[None] | None = None
        try:
            await start_bus(ingest_bus, 1)
            await start_bus(api_bus, 1)
            link.connect_link()
            task = asyncio.create_task(service.run(stop))
            await asyncio.wait_for(subscribed.wait(), 5)
            api_bus.publish(
                RPC_OUTBOX_SUBMIT,
                {
                    "schema": RPC_OUTBOX_SUBMIT.schema,
                    "client_ref": "course-service-0001",
                    "text": "Course demo",
                    "recipients": [1],
                },
                response_topic=RPC_REPLY_API.topic(),
                correlation=b"service-round-trip",
            )
            await settle(lambda: len(replies) == 1)

            def acknowledged() -> bool:
                return bool(
                    link.db.execute("SELECT status FROM deliveries").fetchone()[0] == "acknowledged"
                )

            await settle(acknowledged)
            assert tracker.messages == ["Course demo"]
            assert len(commands) == 1
            assert replies[0].correlation == b"service-round-trip"
            assert_valid(replies[0])
        finally:
            stop.set()
            if task is not None:
                await asyncio.wait_for(task, 5)
            else:
                service.outbox.db.close()
                service.worker.shutdown()
            api_bus.stop()
            ingest_bus.stop()
