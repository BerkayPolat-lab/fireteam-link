# Command post

Raspberry Pi services for Fireteam Link, in the Python package `fireteam_link` (`src/fireteam_link/{ingest,state,outbox,api,storage,bus}`).

## Build, run, and test

Python 3.13 (pinned in `.python-version`), managed with uv 0.13.8 or newer.
Run every command from `commandpost/`.
CI runs the same checks in the `commandpost` job of `.github/workflows/ci.yml`.

| Task | Command |
| --- | --- |
| Install or update the environment | `uv sync` |
| Lint | `uv run ruff check .` (add `--fix` to apply fixes) |
| Format | `uv run ruff format .` |
| Type check (strict) | `uv run mypy` |
| Test | `uv run pytest` |
| Test with coverage | `uv run pytest --cov` |
| Build wheel and sdist | `uv build` |
| Add a dependency | `uv add <pkg>` or `uv add --dev <pkg>` |
| Phase 1 protocol tests | `uv run pytest -m phase1` |
| Regenerate the test vectors | `uv run python -m fireteam_link.protocol.vectors` |
| Check the vectors match the reference | `uv run python -m fireteam_link.protocol.vectors --check` |
| Airtime and channel load table | `uv run python -m fireteam_link.protocol.airtime` |
| Channel simulation (latency and retry limits) | `uv run python -m fireteam_link.protocol.channel_sim` |
| Phase 2 tests | `uv run pytest -m phase2` |
| Phase 3 tests | `uv run pytest -m phase3` |
| Phase 5 tests, including the broker | `FL_REQUIRE_BROKER=1 uv run pytest -m phase5` |
| Drive ingest without hardware (fake gateway and trackers on a pseudo-terminal) | `uv run python ../tools/fake-tracker/fake_tracker.py --help` (see [its README](../tools/fake-tracker/README.md)) |
| Phase 6 isolated state tests (bus double, no broker) | `uv run pytest tests/state -m phase6 -k "not broker"` |
| Phase 6 complete suite, including the broker | `FL_REQUIRE_BROKER=1 uv run pytest -m phase6` |
| Phase 6 state rule branch coverage | `FL_REQUIRE_BROKER=1 uv run pytest -m phase6 --cov=fireteam_link.state.core --cov-branch --cov-report=term-missing --cov-fail-under=100` |
| Regenerate the Phase 6 mission golden file (then review the diff) | `FL_UPDATE_GOLDEN=1 uv run pytest tests/state/test_mission.py` |
| Phase 7 outbox isolated tests | `uv run pytest tests/outbox/test_core.py tests/outbox/test_service.py -m phase7` |
| Phase 7 complete suite, including the broker | `FL_REQUIRE_BROKER=1 uv run pytest -m phase7` |
| Phase 7 outbox coverage | `FL_REQUIRE_BROKER=1 uv run pytest -m phase7 --cov=fireteam_link.outbox --cov-report=term-missing` |
| Outbox command-line options | `uv run python -m fireteam_link.outbox --help` |
| Phase 8 API, bus and storage tests | `FL_REQUIRE_BROKER=1 uv run pytest -m phase8` |
| Phase 8 API coverage | `FL_REQUIRE_BROKER=1 uv run pytest -m phase8 --cov=fireteam_link.api --cov=fireteam_link.storage.views --cov=fireteam_link.state.retention --cov-fail-under=95` |
| Generate the packaged API contract | `uv run python ../tools/ci/generate_api_contract.py` |
| Check the packaged API contract | `uv run python ../tools/ci/generate_api_contract.py --check` |
| API command-line options | `uv run python -m fireteam_link.api --help` |
| Create an operator hash file with an interactive prompt | `uv run python -m fireteam_link.api --set-passphrase --operator-config <private-directory>/api.toml` |
| Purge expired trail points through the state owner | `uv run python -m fireteam_link.state.retention --db <database>` |
| Ingest command-line options | `uv run python -m fireteam_link.ingest --help` |
| Regenerate the firmware constants header | `uv run python -m fireteam_link.protocol.c_header` |
| Check the firmware constants header is current | `uv run python -m fireteam_link.protocol.c_header --check` |
| Re-check recorded bench results | `uv run python -m fireteam_link.bench.verify <check> [...]` (exit 77: not recorded yet) |
| Load a tracker's copied log folder (the `--out` of `tools/bench/tracker_log.py`) | `uv run python -c "from fireteam_link.analysis.tracker_log import load_dir; print(len(load_dir('<folder>')))"` (prints the number of lines) |

- Never edit `uv.lock` by hand; commit it together with `pyproject.toml`.
- pytest treats warnings as errors and runs async tests automatically (`asyncio_mode = "auto"`).
- Put tests under `tests/<service>/`, mirroring `src/fireteam_link/<service>/`.
- `src/fireteam_link/protocol/` is the Python reference for the wire contract in `protocol/spec.md`; it generates `protocol/test-vectors/`, and the services reuse it.
  After changing it, regenerate the vectors and commit them; `test_vectors.py` fails if they drift.
- Every test is marked with its phase (`pytest.mark.phase1`), and with `pytest.mark.req("P1-Rxx")` and `pytest.mark.decision("nnnn")` where it verifies a plan requirement or a decision record; the test report (`tools/test-report/`) reads these markers.
- Ruff also lints and formats the repository scripts in `../tools` (CI runs `uv run ruff check . ../tools`).
- `src/fireteam_link/bench/` is the bench tooling: the bench packet, the boards' `@{...}` records, the serial links, the pass criteria, and the result files that `tools/bench/` writes ([decision 0031](../docs/decisions/0031-bench-scripts.md)).
  Phase 3 adds `air` (the keystore, uplink decoding, and sealed downlinks), `session` (trackers and the gateway served together), and `phase3` (the Phase 3 criteria); results go to `docs/test-reports/bench/phase-<n>/` by each check's phase ([decision 0042](../docs/decisions/0042-bench-build-and-gate.md)).
- `src/fireteam_link/analysis/tracker_log.py` loads the trackers' evaluation logs in the format of `protocol/tracker-log.md` and rejects a malformed line with its file and line number ([decision 0041](../docs/decisions/0041-littlefs-log.md)); Phase 12 reuses it.
- `tests/firmware/` checks the firmware against the documents: the pin headers against decision 0021 and the wiring document, the generated constants header, and that every C host test suite is registered, traced, and run by CI.
- The ingest service has a command-line entry point at `python -m fireteam_link.ingest`.
  Use `--help` for its required serial port, network ID, database, keystore, and MQTT settings.
- The Phase 7 outbox runs with `uv run python -m fireteam_link.outbox --db <database> --mqtt-user fl-outbox --mqtt-password-file <secret-file>`.
  Migrate the database first with `uv run python -m fireteam_link.storage.migrate --db <database>`;
  ingest supplies enabled-device metadata. The outbox reads no device keys and opens no serial port.
  Use `--mqtt-port 18884` with the current isolated Pi bench broker.
  The API submission topic is `fl/v1/rpc/outbox/submit`, with MQTT v5 response topic
  `fl/v1/rpc/reply/api` and nonempty correlation data. Phase 8 exposes it through `POST /api/v1/messages`.
  Decision 0043 defines the last reply window, idempotent timeout recovery and crash boundaries.
- The Phase 8 API runs with `uv run python -m fireteam_link.api --db <database> --operator-config <private-directory>/api.toml --mqtt-user fl-api --mqtt-password-file <broker-secret-file> --origin http://localhost:8080`.
  The default bind address is `127.0.0.1:8080`; set `--host` and repeat `--origin` for explicit additional browser origins.
  Migrate the database before starting services, and create the operator hash file once with the command above.
  The file must have mode `0600`; provisioning refuses to overwrite it and never accepts a plaintext passphrase as a command-line argument.
  All API routes except login and health need the session cookie; writes also require JSON and the configured Origin.
  The API uses one database worker, serves the packaged copy of the authoritative OpenAPI contract, and reads committed SQLite rows for snapshots, submission results and WebSocket frames.
  Mosquitto is required for the broker tests; on macOS use `brew install mosquitto`, without starting a permanent broker service.
  The state worker calls the trail purger hourly in batches of 1,000.
  Pass `--dashboard ../dashboard/dist` to serve the production frontend from the same origin as the API.
- Broker integration tests need both `mosquitto` and `mosquitto_passwd` installed.
  On Debian 12 or Ubuntu 24.04, `sudo apt-get install mosquitto` supplies both tools.
  `FL_REQUIRE_BROKER=1` makes a missing broker fail the tests and is set by CI.
  The tests start temporary brokers on localhost with disposable credentials and isolated databases.


- Run the state worker with `uv run python -m fireteam_link.state --db <database> --mqtt-user fl-state --mqtt-password-file <secret-file>`.
- Run indoor replay, provisioning and migration checks with `uv run pytest -m phase10`.
- Start the isolated real-service demo with `uv run python ../tools/gnss-replay/run.py --rebase --offset-trackers` after building the dashboard and installing Mosquitto.
- Install the systemd services using [the Pi instructions](../deploy/systemd/README.md); Linux CI verifies every unit with `../tools/ci/check_systemd.sh`.
