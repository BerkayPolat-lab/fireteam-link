# 0038: Integer man-down detector driven by sample count

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T7](../phase3-tracker-firmware-plan.md#t7-integer-man-down-detector-driven-by-sample-count)
- **Answers:** "How the man-down detector computes, so that the board, the host, and a Python replay agree exactly"

## Context

[Decision 0006](0006-tracker-interaction.md) and [spec section 9.4](../../protocol/spec.md#94-man-down-detector) define the detector: an impact of at least 2.5 g, an orientation change of at least 60 degrees, 30 s of stillness, then a 15 s countdown.
Phase 11 replays labeled data through the firmware detector and must match the analysis exactly.

## Decision

- `firmware/tracker/core/src/detector.c` works in milli-g and milli-degrees per second only, with the integer thresholds from `constants.json`.
- Time is counted in samples at the fixed 50 Hz rate: 30 s of stillness is exactly 1,500 samples, the countdown 750, the cool-down 500, and the moving window 250.
- Means and deviations come from running sums over ring buffers, so each sample costs constant time.
  A deviation is compared as `n * sum(m^2) - sum(m)^2` against `limit^2 * n^2`, with no square root or division.
- The orientation change compares the dot product of the mean gravity vectors before and after the impact with an integer threshold for 60 degrees, with no trigonometry or floating point.
- Failed reads never enter the buffers or advance the stillness count; 25 in a row raise `IMU_FAULT`, and the next good read clears it.
  The core also counts a silent IMU (no sample for 25 periods) as failed reads, and a countdown ends by the clock if samples stop.
- The integer rules a replay must follow are written at the top of `fl_tracker/detector.h`.
- Traces are CSV fixtures in `firmware/tracker/core/test/traces/`, each with its expected outcome in a header line; `p3_man_down_detector` replays every file in the folder.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Floating point with `sqrt` and `acos` | Results could differ between the host, the board, and Python, so Phase 11 could not match exactly |
| Wall-clock time windows | Scheduling jitter on the board would move the 30 s and 15 s boundaries |

## Consequences

- The boundaries at 1,499 and 1,500 samples and at 749 and 750 samples are tested exactly.
- A Python port of the detector for Phase 11 follows the integer rules in the header and gets the same decisions.

## Departures

- The plan stores recorded traces from the Phase 2 IMU bench work next to the synthetic ones.
  None were recorded yet, so the folder holds the three synthetic traces made by `traces/make_synthetic.py`; recorded traces join the test as soon as they are added to the folder.

## Verified by

- Phase 3: `p3_man_down_detector.c`, including `test_stillness_boundary_1499_and_1500_samples`, `test_countdown_boundary_749_and_750_samples`, `test_orientation_just_under_and_over_60_degrees`, `test_impact_just_under_and_over_2_5_g`, `test_failed_reads_never_count_as_stillness`, `test_detector_arithmetic_is_exact`, and `test_every_trace_ends_in_its_expected_outcome`
- Phase 3: `p3_state_table.c::test_countdown_ends_by_the_clock_if_samples_stop` and `p3_cadence.c::test_acceleration_alone_switches_to_moving`
- CI: the Firmware host tests job.
- Phase 3 gate: the man-down steps of `tools/bench/phase3_gate.py` with injected samples.
