# Raspberry Pi installation

Use a clean Raspberry Pi OS or Debian system with systemd and Python 3.13 available through uv.
Build from the same Git commit as the gateway and trackers.
Use the fake tracker procedure first to verify the checkout without hardware.

1.
   Install system packages `mosquitto`, `nftables`, and `network-manager`.
   Build the dashboard with `npm ci && npm run build` in `dashboard/`.
   Build the Python wheel with `uv build` in `commandpost/`.
2.
   Create the shared database group with `sudo groupadd --system fl-db`.
   Create the service accounts once:

   ```sh
   for role in migrate ingest state outbox api; do
     sudo useradd --system --no-create-home --gid fl-db --shell /usr/sbin/nologin "fl-$role"
   done
   sudo install -d -o fl-migrate -g fl-db -m 2770 /var/lib/fireteam-link
   sudo install -d -o root -g fl-db -m 0750 /etc/fireteam-link
   sudo install -d -m 0755 /opt/fireteam-link /opt/fireteam-link/dashboard
   sudo env UV_PYTHON_INSTALL_DIR=/opt/fireteam-link/python uv python install 3.13 --no-bin
   sudo env UV_PYTHON_INSTALL_DIR=/opt/fireteam-link/python uv venv --python 3.13 /opt/fireteam-link/venv
   sudo uv pip install --python /opt/fireteam-link/venv/bin/python commandpost/dist/*.whl
   sudo cp -R dashboard/dist/. /opt/fireteam-link/dashboard/
   ```

   Run the installation commands from the repository root.
   The interpreter must resolve from the system service environment.
   These commands install the runtime under `/opt/fireteam-link/python`, which is readable by the service accounts.
   A uv-managed interpreter under a user's home is not accessible to these units.
3.
   Install the broker ACL and config as described in [Mosquitto setup](../mosquitto/README.md).
   Give each service its own broker credential, using the same password in the broker password store and in `/etc/fireteam-link/mqtt-<service>.secret`.
   Keep those four source files owned by root with mode 0600. systemd gives each service access to its own file.
4.
   Set up the private operator credential, tracker keystore, and stable gateway serial path:

   ```sh
   sudo /opt/fireteam-link/venv/bin/python -m fireteam_link.api --set-passphrase
   sudo chown fl-api:fl-db /etc/fireteam-link/api.toml
   ls -l /dev/serial/by-id/
   sudoedit /etc/fireteam-link/ingest.env
   ```

   Set `FL_GATEWAY_PORT=/dev/serial/by-id/<gateway>` and `FL_NET_ID=1` in that file.
   Provision trackers following [Tracker provisioning](../provisioning/README.md).
   Set the keystore owner to `fl-ingest:fl-db` and its mode to 0600.
   For an initial launch with no trackers, create a valid empty JSON list instead.
5.
   Install the offline archive as `/var/lib/fireteam-link/tiles/basemap.pmtiles`.
   The included sample covers the classroom demo coordinates only.
   Follow the [basemap procedure](../basemap/README.md) to prepare the area you will test.
6.
   Configure the local access point and firewall using [Network, time, and operator access](../network/README.md).
   Do this from the console or wired maintenance link because changing Wi-Fi will interrupt a wireless SSH session.
7.
   Install and start the services:

   ```sh
   sudo install -m 0644 deploy/systemd/fireteam*.service deploy/systemd/fireteam.target /etc/systemd/system/
   sudo systemd-analyze verify /etc/systemd/system/fireteam*.service /etc/systemd/system/fireteam.target
   sudo systemctl daemon-reload
   sudo systemctl enable --now mosquitto.service fireteam.target
   systemctl status fireteam.target fireteam-migrate.service fireteam-ingest.service fireteam-state.service fireteam-outbox.service fireteam-api.service
   curl --fail http://127.0.0.1/api/v1/health
   ```

The migration unit runs before the writers.
The broker starts before the four services.
The API follows the other services in systemd start order, while the health endpoint reports their actual MQTT presence and gateway readiness.
An empty gateway or a board that has yet to send a valid fix is visible as such in the dashboard.
On upgrades involving a database migration, stop `fireteam.target`, back up the database, install the new wheel and dashboard, and start the target again.

See the [Phase 10 bench checklist](../bench/phase-10.md) for the tests that require the hardware.
