"""Run the command outbox against an already migrated database and authenticated broker."""

import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from fireteam_link.bus.mqtt import MqttSettings
from fireteam_link.outbox.service import OutboxConfig, OutboxService
from fireteam_link.protocol.constants import PI_MQTT_HOST, PI_MQTT_PORT


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m fireteam_link.outbox", description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("/var/lib/fireteam-link/fireteam.db"))
    parser.add_argument("--mqtt-host", default=PI_MQTT_HOST)
    parser.add_argument("--mqtt-port", type=int, default=PI_MQTT_PORT)
    parser.add_argument("--mqtt-user", default=os.environ.get("FL_MQTT_USER"))
    parser.add_argument("--mqtt-password-file", type=Path)
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(levelname)s %(name)s: %(message)s")
    password = os.environ.get("FL_MQTT_PASSWORD")
    if args.mqtt_password_file is not None:
        password = args.mqtt_password_file.read_text().strip()
    config = OutboxConfig(
        args.db, MqttSettings(args.mqtt_host, args.mqtt_port, args.mqtt_user, password)
    )

    async def run() -> None:
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await OutboxService(config, loop).run(stop)

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
