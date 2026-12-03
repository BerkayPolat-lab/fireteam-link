# Mosquitto configuration

This folder holds the broker configuration for the Pi's internal event bus (decision 0014, plan P1).

| File | Installed as | Purpose |
| --- | --- | --- |
| `fireteam.conf` | `/etc/mosquitto/fireteam.conf` | Listener on `127.0.0.1:1883`, no anonymous access, persistence |
| `fireteam.acl` | `/etc/mosquitto/fireteam.acl` | Per-service topic rights |
| `10-fireteam-config.conf` | `/etc/systemd/system/mosquitto.service.d/10-fireteam-config.conf` | Start Mosquitto with the Fireteam Link configuration |

Install the files and reload systemd before starting Mosquitto.
The Fireteam Link configuration defines its own persistence settings.
If an earlier installation put a copy in `/etc/mosquitto/conf.d/`, move that copy to `/etc/mosquitto/fireteam.conf` and install the service drop-in.

```sh
sudo install -m 0644 deploy/mosquitto/fireteam.conf /etc/mosquitto/fireteam.conf
sudo install -o root -g mosquitto -m 0640 deploy/mosquitto/fireteam.acl /etc/mosquitto/fireteam.acl
sudo install -d -m 0755 /etc/systemd/system/mosquitto.service.d
sudo install -m 0644 deploy/mosquitto/10-fireteam-config.conf /etc/systemd/system/mosquitto.service.d/
sudo systemctl daemon-reload
```

The password file `/etc/mosquitto/fireteam.passwd` is generated at provisioning with `mosquitto_passwd` and is never committed.
Set ownership to `root:mosquitto` and mode `0640` so the broker can read it.
It holds one user per service: `fl-ingest`, `fl-state`, `fl-outbox`, and `fl-api`.

The ACL mirrors [`protocol/mqtt/topics.json`](../../protocol/mqtt/topics.json) exactly.
A user may write only the topics its service publishes and read only the topics it subscribes to.
`+` stands for the decimal tracker ID or the service name, and `#` wildcards are not used.
`commandpost/tests/protocol/test_mqtt_contract.py` fails if the ACL and `topics.json` disagree in either direction.

To try the configuration on a development machine, run `mosquitto -c deploy/mosquitto/fireteam.conf -v` after creating a password file at the configured path.
