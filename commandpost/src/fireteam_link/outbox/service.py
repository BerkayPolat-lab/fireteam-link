"""Outbox process with one database worker and a restart-safe periodic scheduler."""

import asyncio
import contextlib
import logging
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from fireteam_link.bus import Bus, Message
from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import DOWN_RESULT, RPC_OUTBOX_SUBMIT, UP_COMMAND_ACK
from fireteam_link.outbox.core import Outbox
from fireteam_link.storage import connect, now_ms

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class OutboxConfig:
    db: Path
    mqtt: MqttSettings = field(default_factory=MqttSettings)
    tick_s: float = 0.1

    def __post_init__(self) -> None:
        if self.tick_s <= 0:
            raise ValueError("tick_s must be positive")


class OutboxService:
    def __init__(
        self,
        config: OutboxConfig,
        loop: asyncio.AbstractEventLoop,
        bus: Bus | None = None,
        clock: Callable[[], int] = now_ms,
    ) -> None:
        self.config, self.loop = config, loop
        self._closing = False
        self.bus = bus or MqttBus("outbox", config.mqtt, loop)
        self.worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="outbox-db")
        try:
            self.outbox = self.worker.submit(
                lambda: Outbox(connect(config.db, "outbox"), self.bus, clock)
            ).result()
        except BaseException:
            self.worker.shutdown()
            raise

    def _submit(self, fn: Callable[[Message], None], message: Message) -> None:
        if not self._closing:
            self.worker.submit(fn, message).add_done_callback(_log_failure)

    async def run(self, stop: asyncio.Event) -> None:
        self.bus.subscribe(RPC_OUTBOX_SUBMIT, lambda m: self._submit(self.outbox.on_submit, m))
        self.bus.subscribe(UP_COMMAND_ACK, lambda m: self._submit(self.outbox.on_ack, m))
        self.bus.subscribe(DOWN_RESULT, lambda m: self._submit(self.outbox.on_result, m))
        try:
            if isinstance(self.bus, MqttBus):
                self.bus.start()
            log.info("outbox running")
            while not stop.is_set():
                try:
                    ready = not isinstance(self.bus, MqttBus) or (
                        self.bus.connected is not None and self.bus.connected.is_set()
                    )
                    if ready:
                        await self.loop.run_in_executor(self.worker, self.outbox.tick)
                except Exception:
                    log.exception("outbox scheduler failed; persisted work will be retried")
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), self.config.tick_s)
        finally:
            self._closing = True
            if isinstance(self.bus, MqttBus):
                self.bus.stop()
            await self.loop.run_in_executor(self.worker, self.outbox.db.close)
            self.worker.shutdown()


def _log_failure(future: "Future[None]") -> None:
    if (exc := future.exception()) is not None:
        log.error("outbox callback failed", exc_info=exc)
