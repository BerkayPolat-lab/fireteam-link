## Project summary

Fireteam Link is an off-grid squad situational awareness system: LoRa wearable trackers, a LoRa-to-USB gateway, Raspberry Pi command-post services, and a browser dashboard.
The source of truth is `docs/Fireteam_Link_Implementation_Proposal.pdf`.
See `README.md` for the full repository layout.

## Repository layout

```
docs/          Proposal (source of truth), plan.md, decisions/
protocol/      Wire contract shared by firmware and Pi, plus test vectors
firmware/
  common/      Portable C shared by both boards, with host tests
  components/  ESP-IDF components shared by both boards (radio, health)
  tracker/     Heltec Wireless Tracker V2 (ESP-IDF, C)
  gateway/     Heltec WiFi LoRa 32 V4 (ESP-IDF, C)
commandpost/   Pi services, Python package fireteam_link:
               ingest, state, outbox, api, storage, bus
dashboard/     React + Vite + Leaflet operator UI
deploy/        Mosquitto config, systemd units, key provisioning
analysis/      Notebooks, field data, Meshtastic baseline
tools/         gnss-replay, fake-tracker, ci (repository guards), test-report, bench
.github/       CI workflow (ci.yml), pull request template
.claude/       Project skills for Claude Code (pull-request, test-report)
```

## Build, run, and test

Each component documents its own commands in a `CLAUDE.md` inside its folder:

- Firmware: `firmware/CLAUDE.md`
- Command post: `commandpost/CLAUDE.md`
- Dashboard: `dashboard/CLAUDE.md`

CI (`.github/workflows/ci.yml`) builds both firmware projects and runs the firmware host tests, runs the command-post checks and tests, and lints, tests, and builds the dashboard on every push to `main` and every pull request.
It also runs the repository guards (secret scan, encryption-off check, tracker I2C check) and the offline basemap check.

### Phase test reports

`tools/test-report/run.sh <phase>` runs a phase's tests and checks and writes `docs/test-reports/phase-<n>.md`, which compares the code with every milestone of that phase in `docs/plan.md` (see `tools/test-report/README.md`).
Use the `/test-report` skill to create or refresh a report, and regenerate it rather than editing it by hand.

### Full system locally

<!-- How to run Mosquitto, the Pi services, the dashboard, and tools/fake-tracker together without hardware. -->

## Conventions

- A milestone in `docs/plan.md` is done only when its run, build, and test commands are documented in the matching component `CLAUDE.md`, and CI covers it where practical.
- Every completed task must be developed on a branch other than `main` and merged through a pull request, unless specified otherwise.
- Every pull request must follow the structure of `.github/pull_request_template.md`; use the `/pull-request` skill to open one.

<!-- Code style, naming, branch and commit conventions, PR review expectations. -->

## Protocol and interface rules

<!-- Where the packet layout, serial framing, MQTT topics, and HTTP routes are defined, and how changes to them must be coordinated across firmware and Pi. -->

## Security

<!-- Key provisioning, where secrets live, and what must never be committed. -->

## Decisions

<!-- How to record a decision in docs/decisions/, and a list of resolved open decisions from the proposal. -->

## Things Claude should not do

<!-- Hard constraints, for example: files not to edit, hardware actions to avoid, commands that need approval. -->
