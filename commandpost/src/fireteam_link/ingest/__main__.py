"""`python -m fireteam_link.ingest`: the ingest service (decision 0013)."""

import argparse
import asyncio
import logging
import os
import signal
from pathlib import Path

from fireteam_link.bus.mqtt import MqttSettings
from fireteam_link.ingest.service import IngestConfig, IngestService
from fireteam_link.protocol.constants import PI_MQTT_HOST, PI_MQTT_PORT

DEFAULT_DB = Path("/var/lib/fireteam-link/fireteam.db")
DEFAULT_KEYSTORE = Path("/etc/fireteam-link/keystore.json")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(prog="python -m fireteam_link.ingest", description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--keystore", type=Path, default=DEFAULT_KEYSTORE)
    parser.add_argument("--port", required=True, help="gateway serial port or pyserial URL")
    parser.add_argument("--net-id", type=int, required=True, help="the team network ID")
    parser.add_argument("--mqtt-host", default=PI_MQTT_HOST)
    parser.add_argument("--mqtt-port", type=int, default=PI_MQTT_PORT)
    parser.add_argument("--mqtt-user", default=os.environ.get("FL_MQTT_USER"))
    parser.add_argument(
        "--mqtt-password-file",
        type=Path,
        help="file holding the broker password (or set FL_MQTT_PASSWORD)",
    )
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=args.log_level, format="%(levelname)s %(name)s: %(message)s")
    password = os.environ.get("FL_MQTT_PASSWORD")
    if args.mqtt_password_file is not None:
        password = args.mqtt_password_file.read_text().strip()
    config = IngestConfig(
        db=args.db,
        keystore=args.keystore,
        port=args.port,
        net_id=args.net_id,
        mqtt=MqttSettings(args.mqtt_host, args.mqtt_port, args.mqtt_user, password),
    )

    async def run() -> None:
        loop = asyncio.get_running_loop()
        stop = asyncio.Event()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, stop.set)
        await IngestService(config, loop).run(stop)

    asyncio.run(run())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
