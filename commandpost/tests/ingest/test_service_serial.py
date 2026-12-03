"""The ingest service on a virtual serial port (plan Phase 5, milestone 1).

A pseudo-terminal pair stands in for the gateway's USB port: the test writes gateway frames to
the master side and ingest's `SerialLink` reads the slave side. Reconnects replace the pty and
re-point a symlink, as udev's stable `/dev/serial/by-id/` name does on the Pi.
"""

import asyncio
import json
import os
import select
import sys
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import pytest

from fireteam_link.bus import MemoryBroker
from fireteam_link.fake_tracker import FakeGateway, FakeTracker, Fix
from fireteam_link.ingest.service import IngestConfig, IngestService
from tests.ingest.conftest import KEY_VER, keystore_json

pytestmark = [
    pytest.mark.phase5,
    pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pseudo-terminal"),
]

FIX = Fix(1_794_787_195, 405_000_123, -740_000_456)


class VirtualPort:
    """The gateway end of a pty pair, reachable by ingest through a stable symlink."""

    def __init__(self, link: Path) -> None:
        self.link = link
        self.master = -1
        self.received = bytearray()
        self.open()

    def open(self) -> None:
        master, slave = os.openpty()
        name = os.ttyname(slave)
        os.close(slave)  # pyserial opens it by name
        self.master = master
        tmp = self.link.with_suffix(".new")
        tmp.unlink(missing_ok=True)
        tmp.symlink_to(name)
        tmp.replace(self.link)

    def close(self) -> None:
        os.close(self.master)
        self.master = -1

    def write(self, data: bytes) -> None:
        os.write(self.master, data)

    def drain(self) -> bytes:
        """Bytes ingest wrote since the last call."""
        while self.master >= 0 and select.select([self.master], [], [], 0)[0]:
            try:
                chunk = os.read(self.master, 4096)
            except OSError:
                break
            if not chunk:
                break
            self.received += chunk
        data, self.received = bytes(self.received), bytearray()
        return data


async def wait_for(condition: Callable[[], bool], limit_s: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + limit_s
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await asyncio.sleep(0.01)


class Harness:
    def __init__(self, tmp_path: Path) -> None:
        from fireteam_link.storage import migrate

        self.db = tmp_path / "fireteam.db"
        migrate(self.db)
        self.keystore = tmp_path / "keystore.json"
        self.keystore.write_text(json.dumps(keystore_json()))
        self.port = VirtualPort(tmp_path / "gateway")
        self.broker = MemoryBroker()
        self.gateway = FakeGateway()
        self.tracker = self.gateway.add(FakeTracker(2, KEY_VER))
        self.stop = asyncio.Event()
        self.service: IngestService | None = None
        self.task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        loop = asyncio.get_running_loop()
        config = IngestConfig(self.db, self.keystore, str(self.port.link), 1, reopen_delay_s=0.05)
        self.service = IngestService(
            config, loop, bus=self.broker.client("ingest"), ack_delay=lambda: 0.0
        )
        self.task = asyncio.create_task(self.service.run(self.stop))
        await self.handshake()

    async def handshake(self) -> None:
        """Waits for HELLO_REQ, answers HELLO, and waits until ingest accepts frames."""
        await wait_for(lambda: self._answer() > 0)
        assert self.service is not None
        service = self.service
        await wait_for(lambda: service.ingest.gateway_ready)

    def _answer(self) -> int:
        answer = self.gateway.feed(self.port.drain())
        if answer:
            self.port.write(answer)
        return self.gateway.hello_requests

    def statuses(self) -> list[int]:
        return [m.payload["counter"] for m in self.broker.on("fl/v1/up/status/+")]

    async def close(self) -> None:
        self.stop.set()
        if self.task is not None:
            await self.task
        if self.port.master >= 0:
            self.port.close()


@pytest.fixture
async def harness(tmp_path: Path) -> AsyncIterator[Harness]:
    h = Harness(tmp_path)
    await h.start()
    yield h
    await h.close()


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0003")
async def test_frames_arrive_once_however_the_bytes_are_split(harness: Harness) -> None:
    h = harness
    frames = [h.gateway.uplink(h.tracker.status(FIX)) for _ in range(6)]

    for byte in frames[0]:  # one byte at a time
        h.port.write(bytes((byte,)))
    h.port.write(frames[1])  # a whole frame
    h.port.write(b"".join(frames[2:]))  # a burst of four
    await wait_for(lambda: len(h.statuses()) == 6)

    assert h.statuses() == [1, 2, 3, 4, 5, 6]


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0003")
async def test_ingest_recovers_from_a_disconnect_mid_frame(harness: Harness) -> None:
    h = harness
    assert h.service is not None
    h.port.write(h.gateway.uplink(h.tracker.status(FIX)))
    await wait_for(lambda: len(h.statuses()) == 1)

    cut = h.gateway.uplink(h.tracker.status(FIX))  # counter 2: half of it is lost
    h.port.write(cut[: len(cut) // 2])
    await asyncio.sleep(0.05)
    h.port.close()
    await wait_for(lambda: not h.service.link.is_open if h.service else False)

    h.port.open()
    await wait_for(lambda: h.service.link.opens >= 2 if h.service else False)
    await h.handshake()
    h.port.write(cut[len(cut) // 2 :])  # the rest of the lost frame: garbage after the restart
    h.port.write(h.gateway.uplink(h.tracker.status(FIX)))  # counter 3
    h.port.write(h.gateway.uplink(h.tracker.status(FIX)))  # counter 4
    await wait_for(lambda: len(h.statuses()) == 3)

    assert h.statuses() == [1, 3, 4]
    assert h.service.ingest.stats.rejected.total() == 0


@pytest.mark.req("P5-R01")
async def test_frames_before_hello_are_ignored(tmp_path: Path) -> None:
    h = Harness(tmp_path)
    loop = asyncio.get_running_loop()
    config = IngestConfig(h.db, h.keystore, str(h.port.link), 1, reopen_delay_s=0.05)
    h.service = IngestService(config, loop, bus=h.broker.client("ingest"))
    h.task = asyncio.create_task(h.service.run(h.stop))
    try:
        await wait_for(lambda: h.service.link.is_open if h.service else False)
        h.port.write(b"ESP-ROM:esp32s3\r\nboot: ok\r\n")  # bootloader text, never framed
        h.port.write(h.gateway.uplink(h.tracker.status(FIX)))  # before HELLO: ignored
        await h.handshake()
        h.port.write(h.gateway.uplink(h.tracker.status(FIX)))
        await wait_for(lambda: len(h.statuses()) == 1)
        assert h.statuses() == [2]
        # The frame after the unframed text is either ignored (no HELLO yet) or, merged with
        # that text, dropped by the decoder; it is never published.
        decoder = h.service.ingest.decoder.stats
        dropped = decoder.cobs_errors + decoder.crc_errors + decoder.short_frames
        assert h.service.ingest.stats.frames_ignored_before_hello + dropped >= 1
    finally:
        await h.close()


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
async def test_a_lost_first_hello_req_is_repeated(tmp_path: Path) -> None:
    """The V4 gateway can miss a HELLO_REQ written as the port opens; ingest must ask again."""
    h = Harness(tmp_path)
    loop = asyncio.get_running_loop()
    config = IngestConfig(h.db, h.keystore, str(h.port.link), 1, reopen_delay_s=0.05)
    h.service = IngestService(config, loop, bus=h.broker.client("ingest"), ack_delay=lambda: 0.0)
    h.task = asyncio.create_task(h.service.run(h.stop))
    try:
        await wait_for(lambda: h.service.link.is_open if h.service else False)
        await wait_for(lambda: len(h.port.drain()) > 0)  # the first HELLO_REQ is lost
        assert not h.service.ingest.gateway_ready
        await h.handshake()  # answered only because ingest asked again
        assert h.service.ingest.stats.hello_retries >= 1
        h.port.write(h.gateway.uplink(h.tracker.status(FIX)))
        await wait_for(lambda: len(h.statuses()) == 1)
    finally:
        await h.close()


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
async def test_a_stuck_gateway_is_reopened_and_recovers(harness: Harness) -> None:
    """A write that times out closes the port, and the reopened link carries frames again."""
    h = harness
    assert h.service is not None
    service = h.service
    asked = h.gateway.hello_requests
    service._submit(service.link.write, b"\x01" * 1_000_000)  # more than the gateway takes
    await wait_for(lambda: service.link.opens >= 2)
    await wait_for(lambda: h._answer() > asked)
    await wait_for(lambda: service.ingest.gateway_ready)
    h.port.write(h.gateway.uplink(h.tracker.status(FIX)))
    await wait_for(lambda: len(h.statuses()) == 1)
