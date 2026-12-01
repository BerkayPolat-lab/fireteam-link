"""Run the SQLite state worker and MQTT subscriptions for the course demo."""

import argparse
import asyncio
import contextlib
import logging
import os
import signal
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fireteam_link.bus.mqtt import MqttBus, MqttSettings
from fireteam_link.bus.topics import NOTIFY_GEOFENCES, UP_STATUS, UP_URGENT
from fireteam_link.state.core import State
from fireteam_link.state.retention import purge_trails
from fireteam_link.storage import connect, now_ms

log = logging.getLogger(__name__)


async def run(db_path: Path, settings: MqttSettings) -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stop.set)
    bus = MqttBus("state", settings, loop)
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="state-db") as worker:
        db = await loop.run_in_executor(worker, connect, db_path, "state")
        state = State(db, bus)

        def submit(fn: Callable[..., None], *args: object) -> None:
            def guarded() -> None:
                try:
                    fn(*args)
                except Exception:
                    log.exception("state worker operation failed")

            if not stop.is_set():
                worker.submit(guarded)

        bus.subscribe(UP_STATUS, lambda msg: submit(state.uplink, msg))
        bus.subscribe(UP_URGENT, lambda msg: submit(state.uplink, msg))
        bus.subscribe(NOTIFY_GEOFENCES, lambda _msg: submit(state.geofences))
        try:
            await loop.run_in_executor(worker, state.geofences)
            bus.start()
            next_purge = 0.0
            while not stop.is_set():
                submit(state.tick)
                if loop.time() >= next_purge:
                    next_purge = loop.time() + 3600
                    at = now_ms()
                    while await loop.run_in_executor(worker, purge_trails, db, at):
                        if stop.is_set():
                            break
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(stop.wait(), 1)
        finally:
            stop.set()
            await asyncio.to_thread(bus.stop)
            await loop.run_in_executor(worker, db.close)


def main(argv: list[str] | None = None) -> int:
    defaults = MqttSettings()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--mqtt-host", default=defaults.host)
    parser.add_argument("--mqtt-port", type=int, default=defaults.port)
    parser.add_argument("--mqtt-user", default=os.environ.get("FL_MQTT_USER"))
    parser.add_argument("--mqtt-password-file", type=Path)
    args = parser.parse_args(argv)
    password = (
        args.mqtt_password_file.read_text().strip()
        if args.mqtt_password_file
        else os.environ.get("FL_MQTT_PASSWORD")
    )
    logging.basicConfig(level=logging.INFO)
    asyncio.run(
        run(args.db, MqttSettings(args.mqtt_host, args.mqtt_port, args.mqtt_user, password))
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
