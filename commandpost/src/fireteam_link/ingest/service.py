"""The ingest process: serial port, broker, and database wired to `Ingest` (decision 0013).

Every call into `Ingest` runs on one worker thread that owns the write connection, so the
service's transactions are serialized and the asyncio loop never blocks on SQLite or the port.
"""

import asyncio
import contextlib
import functools
import logging
import secrets
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from fireteam_link.bus import Bus, Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_COMMAND, DOWN_EVENT_ACK
from fireteam_link.ingest.core import Ingest
from fireteam_link.ingest.keystore import Keystore, load_keystore
from fireteam_link.ingest.serial_link import SerialLink
from fireteam_link.protocol.constants import ACK_JITTER_MAX_MS
from fireteam_link.storage import connect, now_ms

log = logging.getLogger("fireteam_link.ingest")

EXPIRE_PERIOD_S: Final = 1.0
PURGE_PERIOD_S: Final = 3600.0


@dataclass(frozen=True)
class IngestConfig:
    db: Path
    keystore: Path
    port: str  # a device path or any pyserial URL
    net_id: int
    mqtt: MqttSettings = field(default_factory=MqttSettings)
    reopen_delay_s: float = 1.0


def ack_delay_s() -> float:
    """A random 0 to 200 ms wait before an acknowledgment (spec section 8)."""
    return secrets.randbelow(ACK_JITTER_MAX_MS + 1) / 1000


class IngestService:
    def __init__(
        self,
        config: IngestConfig,
        loop: asyncio.AbstractEventLoop,
        bus: Bus | None = None,
        clock: Callable[[], int] = now_ms,
        ack_delay: Callable[[], float] = ack_delay_s,
    ) -> None:
        self.config = config
        self.loop = loop
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ingest-db")
        self.bus: Bus = bus or MqttBus("ingest", config.mqtt, loop)
        self._ack_delay = ack_delay
        self.link = SerialLink(
            config.port,
            on_bytes=lambda data: self._submit(self.ingest.feed, data),
            on_up=lambda: self._submit(self.ingest.link_up),
            on_down=lambda: self._submit(self.ingest.link_down),
            reopen_delay_s=config.reopen_delay_s,
        )
        keystore = load_keystore(config.keystore)
        self.ingest: Ingest = self.worker.submit(self._make_ingest, keystore, clock).result()

    def _make_ingest(self, keystore: Keystore, clock: Callable[[], int]) -> Ingest:
        db = connect(self.config.db, "ingest")
        return Ingest(
            db,
            keystore,
            self.config.net_id,
            self.bus,
            self.link.write,
            clock,
            unsent=self.link.unsent,
        )

    def _submit(self, fn: Callable[..., None], *args: object) -> None:
        future = self.worker.submit(fn, *args)
        future.add_done_callback(_log_failure)

    def _on_event_ack(self, message: Message) -> None:
        self.loop.call_later(
            self._ack_delay(), self._submit, self.ingest.on_event_ack_request, message
        )

    def _on_command(self, message: Message) -> None:
        self._submit(self.ingest.on_command_request, message)

    async def run(self, stop: asyncio.Event) -> None:
        self.bus.subscribe(DOWN_EVENT_ACK, self._on_event_ack)
        self.bus.subscribe(DOWN_COMMAND, self._on_command)
        if isinstance(self.bus, MqttBus):
            self.bus.start()
        self.link.start()
        log.info("ingest running: port %s, network %d", self.config.port, self.config.net_id)
        last_purge = 0.0
        try:
            while not stop.is_set():
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), EXPIRE_PERIOD_S)
                self._submit(self.ingest.expire_inflight)
                self._submit(self.ingest.request_hello)
                if self.loop.time() - last_purge >= PURGE_PERIOD_S:
                    last_purge = self.loop.time()
                    self._submit(functools.partial(_purge, self.ingest))
        finally:
            self.link.stop()
            if isinstance(self.bus, MqttBus):
                self.bus.stop()
            self.worker.submit(self.ingest.db.close).result()
            self.worker.shutdown()


def _purge(ingest: Ingest) -> None:
    removed = ingest.purge()
    if removed:
        log.info("purged %d old packet and rejection rows", removed)


def _log_failure(future: "Future[None]") -> None:
    exc = future.exception()
    if exc is not None:
        log.error("ingest call failed", exc_info=exc)
