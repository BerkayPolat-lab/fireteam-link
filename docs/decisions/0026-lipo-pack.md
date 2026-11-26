# 0026: LiPo pack acceptance and the battery-life test

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B6](../phase2-hardware-bringup-plan.md#b6-lipo-pack-acceptance-and-runtime-measurement)
- **Answers:** "Whether the team's 3.7 V LiPo pack can power a tracker, and how its 12 h runtime is measured"

## Context

[`plan.md` Phase 2](../plan.md#phase-2-hardware-bring-up) replaces the proposal's 10,000 mAh power bank with the JLJLUP 3.7 V LiPo pack the team already has, and calls that an assumption to test before any tracker firmware relies on it.
The Wireless Tracker V2 has a 1.25 mm two-pin battery connector and an on-board charger.
The proposal's battery-life metric is at least 12 h at normal update rates.

## Decision

- Acceptance, recorded with `tools/bench/record.py lipo` before and during the first connection:
  - the pack's polarity is measured with a multimeter and matches the board's markings;
  - the plug fits the 1.25 mm connector, or a short adapter is made and its polarity measured again;
  - the first charge is supervised, from the tracker's USB port, with a USB power meter showing the charge current at or below the pack's rated charge current, and the pack's temperature checked by hand;
  - the tracker then boots on the pack alone and the gateway receives a bench packet from it.
- The field load for the runtime test is the bring-up firmware's `mode load`, its boot default:
  - GNSS on;
  - continuous LoRa receive;
  - a 45-byte bench packet every 10 s, the size and airtime of an encrypted `STATUS`;
  - the IMU at 50 Hz and a battery reading every 10 s;
  - the display backlight on for 30 s every 10 minutes.
- Runtime is measured on two trackers from full charge until they stop; the result is the uptime in each tracker's last packet logged at the gateway (`tools/bench/battery_life.py`).
- The average current under the same load is measured for 10 minutes on the battery lead with a power profiler in ammeter mode, so runtime can be re-estimated when later firmware changes the load.
- If either battery milestone fails, a pull request updates the proposal's battery hardware and the battery-life metric before Phase 3 starts.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Estimate runtime from the average current alone | A model is not the measured 12 h the metric needs, and misses the pack's real capacity |
| One tracker | One unit cannot show whether a pass or a fail is typical |
| Connect first, check polarity if it does not boot | A reversed LiPo destroys the charger at once |

## Consequences

- The battery assumption is settled on real packs before Phase 3 depends on it.
- The measured current gives every later phase a way to re-estimate runtime without another 12 h run.
- The discharge log provides the data that replaces the provisional table of [decision 0025](0025-battery-reading.md).

## Departures

- The plan's field load wakes the display as in decision 0006.
  The display driver arrives in Phase 3, so the bring-up load switches only the backlight on that schedule; the backlight dominates the display's current.

## Verified by

- Phase 2: `commandpost/tests/bench/test_bench.py::test_battery_life_criteria_follow_the_plan`
- Phase 2: `commandpost/tests/bench/test_bench.py::test_each_criterion_fails_on_its_own` for the `lipo` and `battery_life` criteria.
- CI: the Command post job.
- Phase 2 bench: `tools/bench/record.py lipo` and `tools/bench/battery_life.py` on two trackers.
