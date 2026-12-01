# Indoor GNSS replay

Replay feeds encrypted fake tracker packets and USB-framed radio data through ingest, the state worker, Mosquitto and the HTTP/WebSocket API.
The demo uses a temporary database and a loopback broker with disposable credentials.
It works without Pi hardware.
The sample recording has synthetic points near the included basemap.

Install Mosquitto and uv, then run from the repository root:

```sh
npm --prefix dashboard ci
npm --prefix dashboard run build
uv sync --directory commandpost --locked
uv run --project commandpost python tools/gnss-replay/run.py --rebase --offset-trackers
```

Open [the local dashboard](http://127.0.0.1:4180) and sign in with `local-course-demo`.
The value is for the disposable loopback demo only.
Press Ctrl-C in the replay terminal to stop the services.
If the port is busy, use `--port` and the matching browser URL.

Supply a JSON array with integer `fix_time` (Unix seconds), `lat_e7` and `lon_e7` fields using `--track`.
Points must be in strictly increasing sample time.
By default, sample times and coordinates are preserved and the file is replayed twice.
Use a matching basemap for custom recordings and the dashboard's historical trail view for older points.
For recordings beyond the 30-day retention window, use `--rebase` to shift all timestamps by a common offset.
Use `--offset-trackers` with the sample to separate otherwise overlapping markers.

Run `uv run pytest -m phase10` from `commandpost/` or run `npm run check:demo` from `dashboard/` for the automated checks.
