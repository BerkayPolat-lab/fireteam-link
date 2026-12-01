# 0042: Bench build and gate harness

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T11](../phase3-tracker-firmware-plan.md#t11-bench-build-and-gate-harness)
- **Answers:** "How the Phase 3 gate is run on hardware, and how the field image stays free of bench controls"

## Context

The Phase 3 gate is a one-hour run of three trackers and the gateway with SOS, man-down with cancel and to expiry, commands, forced relay, and a replay check.
It must be repeatable without someone dropping a board at the right moment, and the field image must not let anyone trigger alarms or read state over USB.

## Decision

- `firmware/tracker/sdkconfig.bench` enables `CONFIG_FL_BENCH_CONSOLE`; the bench image is built with
  `idf.py -C tracker -B tracker/build-bench -D SDKCONFIG=build-bench/sdkconfig -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;sdkconfig.bench" build`.
- The bench console keeps every Phase 2 command and adds `btn`, `imu set|fail|impact|live`, `relay_only`, `state`, `log ls|dump|clear|stream`, `display test`, and `reboot`.
  Injected events go through the app task's queue like real ones.
- The field image leaves `console.c` out entirely; `tools/ci/check_field_build.sh` fails CI if `sdkconfig.defaults` or the generated configuration enables the console or the field ELF links it.
- Relay-only mode makes the tracker ignore downlinks heard directly from the command post, and the harness discards its uplinks heard directly, so its traffic in both directions must go through a relay.
- The harness is `tools/bench/phase3_gate.py` on `fireteam_link.bench`:
  - `air`: the keystore, the Phase 1 reference decoder for every uplink, and sealed `EVENT_ACK` and `COMMAND` downlinks, with a downlink counter started from the clock because trackers keep their replay window across runs;
  - `session`: the gateway and the consoles served together, automatic acknowledgments, relay-only filtering, and each tracker's streamed log;
  - `phase3`: the criteria of the Phase 3 checks and the helpers they use (cadence from logs, counter reuse).
- Result files go to `docs/test-reports/bench/phase-3/` and are re-checked like Phase 2's ([decision 0031](0031-bench-scripts.md)).
  The Phase 3 checks are `crypto_vectors` (P3-R01), `reboot_persistence` (P3-R09), `tracker_log` (P3-R10), `phase3_gate` (P3-G1), and `smoke_phase3` (P3-G2, `smoke.py --phase3`).
- Bench trackers use fresh per-device keys from [provisioning](../../deploy/provisioning/README.md), never the public vector keys.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Physical drops and shielding | Not repeatable, and shielding leaks |
| A console in every build, locked by a flag | The code would still be in the field image |

## Consequences

- The hour-long gate is scripted and its evidence re-checkable.
- The same scripts serve later phases' regression runs.

## Departures

None.

## Verified by

- Phase 3: `p3_relay.c::test_relay_only_mode_drops_direct_downlinks`
- Phase 3: `commandpost/tests/bench/test_phase3.py`, including `test_each_gate_criterion_fails_on_its_own`, `test_relay_only_keeps_relayed_copies_and_discards_direct_ones`, `test_the_session_acknowledges_urgent_events`, and `test_phase3_results_go_to_their_own_folder`
- CI: the Firmware (tracker) job's field-image and bench-image steps.
- Phase 3 gate: `tools/bench/phase3_gate.py` (P3-G1).
