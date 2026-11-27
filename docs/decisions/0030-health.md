# 0030: Health records and watchdogs

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B10](../phase2-hardware-bringup-plan.md#b10-health-telemetry-and-watchdogs)
- **Answers:** "How the 30 minute gate run and the smoke test detect resets, stalls, bus errors, and leaks"

## Context

The Phase 2 gate asks for 30 minutes of every peripheral at once "with no resets, no watchdog triggers, no bus errors, and stable free heap", and a 5 minute smoke test that later gates reuse.
Those must be numbers a script reads, not something a person watches.

## Decision

- Both boards enable the task watchdog with a 5 s timeout that panics and resets.
  Every task that loops on a period is subscribed: GNSS, IMU, inputs, radio, and health on the tracker; USB reader, USB writer, radio, and heartbeat on the gateway.
  Tasks that only wait for work (the buzzer and the console) are not, because they may wait indefinitely.
  The brownout detector stays on.
- Every boot emits a `boot` record with the reset reason.
- Every 10 s each board emits a `health` record from [`fl_health`](../../firmware/components/fl_health/fl_health.c):
  uptime, reset reason, free heap and its lowest point, each watched task's lowest free stack, and the board's counters.
  - Tracker: `i2c_err`, `imu_fault`, `gnss_err` (checksum, malformed, and overflowed sentences), `adc_err`, `fix`, `bat_mv`, and the radio's `rx_ok`, `rx_crc_err`, `tx_ok`, `tx_failed`, `cad_busy`, `radio_err`.
  - Gateway: `serial_err`, `radio_err`, `cad_busy`, and whether USB is connected.
- The tracker prints the record on its console and the gateway sends it inside a `LOG` frame.
- A stability run passes when, over its whole length:
  - uptime always increases and no `boot` record or new gateway `boot_id` appears;
  - the bus and radio error counters do not change (tracker `i2c_err`, `gnss_err`, `adc_err`, `radio_err`; gateway `serial_err`, `radio_err`), while packets that fail the radio CRC are reported but not judged, because they come from interference on the air;
  - `IMU_FAULT` is never raised;
  - free heap stays within 8 KB after the first minute;
  - at least 99% of the tracker's packets reach the Pi.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Watch the serial log by eye | Not repeatable, and misses a reset that happens between glances |
| Core dumps to flash | Useful later for diagnosis; the gate only needs to know that a reset happened |

## Consequences

- The full-phase run and the smoke test share one set of criteria, so a later gate that reruns the smoke test applies the Phase 2 standard automatically.
- A task that stalls for 5 s resets its board, and the next `boot` record names the watchdog.

## Departures

None.

## Verified by

- Phase 2: `commandpost/tests/bench/test_bench.py::test_stability_runs_share_the_health_criteria`
- Phase 2: `commandpost/tests/bench/test_bench.py::test_each_criterion_fails_on_its_own` for the `full_run` and `smoke` criteria.
- CI: the Firmware job builds both images with the watchdog configuration.
- Phase 2 bench: `tools/bench/full_run.py` (30 minutes on the pack) and `tools/bench/smoke.py` (5 minutes).
