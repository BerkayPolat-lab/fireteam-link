# Fireteam Link

Off-grid squad situational awareness over encrypted 915 MHz LoRa.

Three wearable trackers report each teammate's position and status to a Raspberry Pi 5 command post.
The trackers detect man-down events automatically, send SOS alerts, and relay packets for teammates who are out of direct radio range.
The leader watches a live map in a local browser and sends short messages back to the field, with per-tracker delivery confirmation.

The source of truth for scope and behavior is the [implementation proposal](docs/Fireteam_Link_Implementation_Proposal.pdf).
If code and proposal disagree, raise it with the team and record the outcome in [`docs/decisions/`](docs/decisions/).

For the Pi 3 B+ lab setup, see the [USB hookup and hardware identification guide](deploy/bench/README.md).

## Architecture at a glance

```
Wearable 1 ─┐
Wearable 2 ─┼── LoRa 915 MHz ──> Gateway (Heltec V4) ── USB serial ──> Raspberry Pi 5
Wearable 3 ─┘   (W3 relays via W2)                                       │
                                                                         ├─ Ingest (crypto + serial)
                                                                         ├─ Team state + alert engine
                                                                         ├─ Command outbox (ACK + retry)
                                                                         ├─ Mosquitto MQTT (internal bus)
                                                                         └─ FastAPI + SQLite ── HTTP/WebSocket ──> Dashboard
```

## Repository layout

```
fireteam-link/
├── README.md                  This file
├── CLAUDE.md                  Guidance for Claude Code sessions; links to each component's CLAUDE.md
├── .claude/skills/            Project Claude Code skills (pull-request, test-report)
├── .github/
│   ├── pull_request_template.md   Required structure for every PR
│   └── workflows/ci.yml       CI: firmware builds and host tests, command-post checks, dashboard checks
├── docs/
│   ├── Fireteam_Link_Implementation_Proposal.pdf   Source of truth
│   ├── plan.md                Phased implementation plan and progress checklist
│   ├── decisions/             Architecture decision records (resolves the proposal's open decisions)
│   ├── hardware/              Tracker wiring and pin map
│   └── test-reports/          Generated phase test reports, their requirements files, bench results
│
├── protocol/                  Shared wire contract between firmware and Pi
│   ├── spec.md                Protocol specification: packets, framing, radio, timing, MQTT, storage, API
│   ├── constants.json         Every protocol constant, checked against the spec and the code
│   ├── mqtt/                  MQTT topic table and JSON Schemas with example payloads
│   ├── storage/               Reference SQLite schema
│   ├── api/                   OpenAPI document, WebSocket message schema, synchronization cases
│   └── test-vectors/          Known-good encoded/encrypted frames used by both C and Python tests
│
├── firmware/                  ESP-IDF projects (C, FreeRTOS)
│   ├── CLAUDE.md              Firmware build, upload, and test commands
│   ├── common/                Portable C shared by tracker and gateway: framing, NMEA, units, debounce
│   │   ├── include/fl/        Headers, including the generated constants.h
│   │   ├── src/
│   │   └── test/              Host tests (Unity, CTest), run in CI
│   ├── components/            ESP-IDF components shared by both boards: radio (RadioLib), health
│   ├── tracker/               Heltec Wireless Tracker V2: GNSS, MPU-6050, man-down, SOS, relay
│   │   ├── CMakeLists.txt
│   │   ├── sdkconfig.defaults
│   │   └── main/
│   └── gateway/               Heltec WiFi LoRa 32 V4: LoRa <-> USB serial bridge
│       ├── CMakeLists.txt
│       ├── sdkconfig.defaults
│       └── main/
│
├── commandpost/               Raspberry Pi services (Python 3.13, uv)
│   ├── CLAUDE.md              Command-post build, run, and test commands
│   ├── pyproject.toml         Dependencies and tool config (Ruff, mypy, pytest)
│   ├── uv.lock                Locked dependency versions
│   ├── src/fireteam_link/
│   │   ├── protocol/          Python reference of the wire contract; generates the test vectors
│   │   ├── bench/             Phase 2 bench tooling: serial links, pass criteria, result files
│   │   ├── ingest/            Serial I/O, decrypt and validate, replay and duplicate checks, downlink encoding
│   │   ├── state/             Team state, trails, alert engine (SOS, man-down, comms loss, geofence)
│   │   ├── outbox/            Command queue, per-recipient delivery, ACK matching, retry with backoff
│   │   ├── api/               FastAPI routes, team snapshot, WebSocket live updates
│   │   ├── storage/           SQLite schema, migrations, repositories
│   │   └── bus/               MQTT topics, payload models, client helpers
│   └── tests/                 pytest suites, mirroring src/ by service
│       ├── ingest/
│       ├── state/
│       ├── outbox/
│       └── api/
│
├── dashboard/                 Operator UI (React + TypeScript + Vite + Leaflet + Leaflet.draw, Node 24)
│   ├── CLAUDE.md              Dashboard build, run, and test commands
│   ├── package.json           Scripts and dependencies (oxlint, Prettier, Vitest)
│   ├── public/                Static assets, offline basemap tiles
│   └── src/
│       ├── api/               REST client and WebSocket sync
│       ├── components/        Status cards, alert feed, message composer
│       ├── map/               Team markers, trails, geofence editing
│       └── state/             Client-side store (snapshot + live updates)
│
├── deploy/                    Running the command post on the Pi
│   ├── mosquitto/             Broker configuration
│   ├── systemd/               Service units for each Pi process
│   └── provisioning/          Per-device key and identity provisioning (no secrets committed)
│
├── analysis/                  Evaluation and tuning
│   ├── notebooks/             Jupyter + pandas: man-down labeling, delivery and latency analysis
│   ├── data/                  Field logs and recorded tracks (large raw files are git-ignored)
│   └── meshtastic-baseline/   Baseline configuration and results for the Meshtastic comparison
│
└── tools/                     Development utilities
    ├── gnss-replay/           Feed recorded GNSS tracks into the pipeline for indoor testing
    ├── fake-tracker/          Simulated trackers that speak the protocol without hardware
    ├── ci/                    Repository guards run in CI (secret scan, encryption off, tracker I2C)
    ├── bench/                 Hardware bench checks and the smoke test (Phase 2 onward)
    └── test-report/           Phase test report generator (run.sh <phase>)
```

## Component ownership

| Component | Path | Stack |
| --- | --- | --- |
| Tracker firmware | `firmware/tracker/` | ESP-IDF in C, FreeRTOS, RadioLib, NMEA parser, `espressif/mpu6050`, LVGL, mbedTLS |
| Gateway firmware | `firmware/gateway/` | ESP-IDF in C, FreeRTOS, RadioLib |
| Wire protocol | `protocol/`, `firmware/common/` | Packet layout, serial framing, AES-GCM |
| Pi ingest | `commandpost/src/fireteam_link/ingest/` | Python 3, pyserial, cryptography, paho-mqtt |
| Team state and alerts | `commandpost/src/fireteam_link/state/` | Python asyncio, Shapely, pytest |
| Command outbox | `commandpost/src/fireteam_link/outbox/` | Python, SQLite |
| Bus, storage, API | `commandpost/src/fireteam_link/{bus,storage,api}/` | Mosquitto MQTT, SQLite, FastAPI, WebSockets |
| Dashboard | `dashboard/` | React, Vite, Leaflet, Leaflet.draw |
| Analysis and baseline | `analysis/` | Jupyter, pandas, Meshtastic firmware |

## Evaluation targets

| Metric | Target |
| --- | --- |
| Position accuracy | Median error ≤ 5 m |
| Packet delivery | ≥ 90% at 300 m line of sight |
| Alert latency | Median < 3 s direct, < 6 s relayed |
| Man-down | ≥ 90% detected, ≤ 1 false alert after countdown |
| Relay effectiveness | ≥ 90% of out-of-range tracker packets delivered |
| Battery life | ≥ 12 hours on the team's 3.7 V LiPo pack (an assumption tested first in Phase 2, see `docs/plan.md`) |
| Meshtastic baseline | Delivery and latency reported side by side |

See section 05 of the proposal for the measurement method behind each target.
