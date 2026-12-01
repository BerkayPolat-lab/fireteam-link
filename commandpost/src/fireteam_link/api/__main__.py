"""Run the API, or provision its operator hash using an interactive terminal prompt."""

import argparse
import getpass
import os
from pathlib import Path

import uvicorn

from fireteam_link.api.app import ApiConfig, create_app
from fireteam_link.api.auth import Credential
from fireteam_link.bus.mqtt import MqttSettings
from fireteam_link.protocol.constants import PI_MQTT_HOST, PI_MQTT_PORT


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=Path("/var/lib/fireteam-link/fireteam.db"))
    parser.add_argument("--operator-config", type=Path, default=Path("/etc/fireteam-link/api.toml"))
    parser.add_argument(
        "--set-passphrase",
        action="store_true",
        help="create a new mode-0600 operator config and exit",
    )
    parser.add_argument("--origin", action="append", help="allowed browser origin; may be repeated")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument(
        "--dashboard", type=Path, help="directory containing the production dashboard build"
    )
    parser.add_argument("--tiles", type=Path, default=Path("/var/lib/fireteam-link/tiles"))
    parser.add_argument("--mqtt-host", default=PI_MQTT_HOST)
    parser.add_argument("--mqtt-port", type=int, default=PI_MQTT_PORT)
    parser.add_argument("--mqtt-user", default=os.environ.get("FL_MQTT_USER"))
    parser.add_argument("--mqtt-password-file", type=Path)
    args = parser.parse_args(argv)
    if args.set_passphrase:
        passphrase = getpass.getpass("New operator passphrase: ")
        if not 1 <= len(passphrase) <= 256 or passphrase != getpass.getpass("Confirm passphrase: "):
            parser.error("passphrases must match and contain 1 to 256 characters")
        # Exclusive creation prevents accidentally replacing a running service's credentials.
        fd = os.open(args.operator_config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            stream.write(Credential.create(passphrase).toml())
            stream.flush()
            os.fsync(stream.fileno())
        return 0
    password = os.environ.get("FL_MQTT_PASSWORD")
    if args.mqtt_password_file:
        password = args.mqtt_password_file.read_text().strip()
    config = ApiConfig(
        args.db,
        Credential.load(args.operator_config),
        tuple(args.origin or ["http://fireteam.lan"]),
        MqttSettings(args.mqtt_host, args.mqtt_port, args.mqtt_user, password),
        args.tiles,
        dashboard=args.dashboard,
    )
    uvicorn.run(create_app(config), host=args.host, port=args.port, proxy_headers=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
