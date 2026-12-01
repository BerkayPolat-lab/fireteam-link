"""Executable service wiring, shutdown, and resilient scheduling for Phase 7."""

import asyncio
import logging
import subprocess
import sys
from pathlib import Path

import pytest

from fireteam_link.bus import Message
from fireteam_link.bus.base import message_for
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_COMMAND, RPC_OUTBOX_SUBMIT, RPC_REPLY_API
from fireteam_link.outbox import __main__ as cli
from fireteam_link.outbox.__main__ import parse_args
from fireteam_link.outbox.service import OutboxConfig, OutboxService, _log_failure
from fireteam_link.storage import SchemaVersionError
from tests.outbox.conftest import Rig

pytestmark = [pytest.mark.phase7, pytest.mark.req("P7-R06")]


async def test_service_serializes_submission_scheduling_and_stops_cleanly(rig: Rig) -> None:
    loop = asyncio.get_running_loop()
    service = OutboxService(
        OutboxConfig(rig.path, tick_s=0.01), loop, rig.broker.client("outbox"), rig.clock
    )
    stop, replied, sent = asyncio.Event(), asyncio.Event(), asyncio.Event()

    def received(_message: Message) -> None:
        loop.call_soon_threadsafe(replied.set)

    def command(_message: Message) -> None:
        loop.call_soon_threadsafe(sent.set)

    rig.broker.client("api").subscribe(RPC_REPLY_API, received)
    rig.broker.client("ingest").subscribe(DOWN_COMMAND, command)
    task = asyncio.create_task(service.run(stop))
    try:
        # The service registers its handlers before the first scheduler iteration completes.
        await asyncio.sleep(0)
        rig.broker.client("api").publish(
            RPC_OUTBOX_SUBMIT,
            {
                "schema": RPC_OUTBOX_SUBMIT.schema,
                "client_ref": "course-service-0001",
                "text": "Hello",
                "recipients": [1],
            },
            response_topic=RPC_REPLY_API.topic(),
            correlation=b"service-test",
        )
        await asyncio.wait_for(replied.wait(), 3)
        await asyncio.wait_for(sent.wait(), 3)
        rig.broker.deliver(rig.ack())
        # A worker barrier ensures that ACK processing finishes before shutdown.
        await loop.run_in_executor(service.worker, lambda: None)
        assert rig.rows("deliveries")[0]["status"] == "acknowledged"
    finally:
        stop.set()
        await asyncio.wait_for(task, 3)
    assert service.worker._shutdown
    # A callback already queued on the asyncio loop during shutdown must not hit a closed DB.
    service._submit(service.outbox.on_ack, rig.ack())


async def test_scheduler_failure_is_logged_and_durable_work_retried(
    rig: Rig, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    loop = asyncio.get_running_loop()
    service = OutboxService(
        OutboxConfig(rig.path, tick_s=0.01), loop, rig.broker.client("outbox"), rig.clock
    )
    stop = asyncio.Event()
    calls = 0

    def tick() -> None:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("temporary database failure")
        loop.call_soon_threadsafe(stop.set)

    monkeypatch.setattr(service.outbox, "tick", tick)
    with caplog.at_level(logging.ERROR):
        await asyncio.wait_for(service.run(stop), 3)
    assert calls == 2
    assert "temporary database failure" in caplog.text


def test_cli_parses_database_and_broker_settings(tmp_path: Path) -> None:
    args = parse_args(
        [
            "--db",
            str(tmp_path / "course.db"),
            "--mqtt-port",
            "18884",
            "--mqtt-user",
            "fl-outbox",
            "--mqtt-password-file",
            "/tmp/course-secret",
        ]
    )
    assert args.db == tmp_path / "course.db"
    assert args.mqtt_port == 18884
    assert args.mqtt_user == "fl-outbox"
    assert args.mqtt_password_file == Path("/tmp/course-secret")


def test_invalid_config_and_unmigrated_database_fail_early(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="positive"):
        OutboxConfig(tmp_path / "missing.db", tick_s=0)
    loop = asyncio.new_event_loop()
    try:
        with pytest.raises(SchemaVersionError, match="migrate"):
            OutboxService(OutboxConfig(tmp_path / "missing.db"), loop)
    finally:
        loop.close()


def test_callback_failures_are_reported(caplog: pytest.LogCaptureFixture) -> None:
    from concurrent.futures import Future

    future: Future[None] = Future()
    future.set_exception(RuntimeError("callback failed"))
    with caplog.at_level(logging.ERROR):
        _log_failure(future)
    assert "callback failed" in caplog.text


@pytest.mark.req("P7-R01")
def test_invalid_submission_does_not_create_work(rig: Rig) -> None:
    p = {
        "schema": RPC_OUTBOX_SUBMIT.schema,
        "client_ref": "short",
        "text": "Hello",
        "recipients": [1],
    }
    rig.box.on_submit(message_for(RPC_OUTBOX_SUBMIT, p, RPC_REPLY_API.topic(), b"invalid"))
    assert rig.rows("messages") == []


@pytest.mark.parametrize("password_file", [False, True])
def test_main_loads_broker_credentials_and_registers_shutdown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, password_file: bool
) -> None:
    monkeypatch.setenv("FL_MQTT_PASSWORD", "test-only-environment")
    secret = tmp_path / "password"
    secret.write_text("test-only-file\n")
    seen: list[OutboxConfig] = []

    class StubService:
        def __init__(self, config: OutboxConfig, _loop: asyncio.AbstractEventLoop) -> None:
            seen.append(config)

        async def run(self, stop: asyncio.Event) -> None:
            stop.set()

    monkeypatch.setattr(cli, "OutboxService", StubService)
    argv = ["--db", str(tmp_path / "demo.db"), "--mqtt-user", "fl-outbox"]
    if password_file:
        argv += ["--mqtt-password-file", str(secret)]
    assert cli.main(argv) == 0
    assert seen[0].mqtt.password == ("test-only-file" if password_file else "test-only-environment")


def test_module_has_executable_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "fireteam_link.outbox", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--mqtt-password-file" in result.stdout


async def test_disconnected_broker_does_not_consume_attempts(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.submit([1])
    loop = asyncio.get_running_loop()
    bus = MqttBus("outbox", MqttSettings(), loop)
    monkeypatch.setattr(bus, "start", lambda: None)
    monkeypatch.setattr(bus, "stop", lambda: None)
    service = OutboxService(OutboxConfig(rig.path, tick_s=0.01), loop, bus, rig.clock)
    stop = asyncio.Event()

    def published(spec: object, _payload: object, **_parts: object) -> None:
        if spec == DOWN_COMMAND:
            loop.call_soon_threadsafe(stop.set)

    monkeypatch.setattr(bus, "publish", published)
    task = asyncio.create_task(service.run(stop))
    try:
        await asyncio.sleep(0.03)
        assert rig.rows("delivery_attempts") == []
        assert bus.connected is not None
        bus.connected.set()
        await asyncio.wait_for(task, 3)
        assert rig.rows("deliveries")[0]["attempts"] == 1
    finally:
        stop.set()
        await task
