# Mosquitto configuration

This folder holds the broker configuration for the Pi's internal event bus (decision 0014, plan P1).

| File | Installed as | Purpose |
| --- | --- | --- |
| `fireteam.conf` | `/etc/mosquitto/conf.d/fireteam.conf` | Listener on `127.0.0.1:1883`, no anonymous access, persistence |
| `fireteam.acl` | `/etc/mosquitto/fireteam.acl` | Per-service topic rights |

The password file `/etc/mosquitto/fireteam.passwd` is generated at provisioning with `mosquitto_passwd` and is never committed.
It holds one user per service: `fl-ingest`, `fl-state`, `fl-outbox`, and `fl-api`.

The ACL mirrors [`protocol/mqtt/topics.json`](../../protocol/mqtt/topics.json) exactly.
A user may write only the topics its service publishes and read only the topics it subscribes to.
`+` stands for the decimal tracker ID or the service name, and `#` wildcards are not used.
`commandpost/tests/protocol/test_mqtt_contract.py` fails if the ACL and `topics.json` disagree in either direction.

To try the configuration on a development machine, run `mosquitto -c deploy/mosquitto/fireteam.conf -v` after creating a password file at the configured path.
