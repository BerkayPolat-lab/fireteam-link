# 0025: Battery reading and percentage

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B5](../phase2-hardware-bringup-plan.md#b5-battery-voltage-from-a-calibrated-gated-divider)
- **Answers:** "How the tracker measures its battery, how readings are corrected per board, and how voltage maps to a percentage and `LOW_BATTERY`"

## Context

`STATUS` carries `battery_mv` and the `LOW_BATTERY` flag ([spec section 3.3](../../protocol/spec.md#33-bodies)).
The milestone needs readings within 0.05 V of a multimeter at three supply voltages and on the LiPo pack.
The ADC's own calibration and the nominal divider ratio together leave larger errors than that.

## Decision

- The battery divider feeds GPIO1 (ADC1 channel 0), and is connected only during a reading by pulling GPIO2 up, then pulled down again ([decision 0021](0021-pin-assignments.md)).
- Readings use the one-shot ADC driver at 2.5 dB attenuation with curve-fitting calibration, 16 samples averaged after a 10 ms settle, every 10 s.
- The divider ratio is 5.12: the nominal 4.9 times the 1.045 that Meshtastic measured on this board.
- Each tracker gets a two-point correction from `bat cal`: the reported value at a low and a high supply voltage against a multimeter gives a gain in parts per million and an offset in millivolts.
  Gains outside 0.5 to 1.5 and offsets beyond ±1000 mV are refused.
  The values are written at provisioning as `bat_gain_ppm` and `bat_off_mv` (32-bit integers) in namespace `fl_cal` of the read-only `fl_keys` partition ([decision 0007](0007-key-provisioning.md)); without them the reading is uncorrected and `calibrated` is false.
- The percentage comes from a piecewise-linear table in [`firmware/common/src/battery.c`](../../firmware/common/src/battery.c), clamped to 0 and 100.
- `LOW_BATTERY` is set below 3550 mV.
- The table and the threshold are provisional until the battery-life run measures the pack's discharge under the field load; the threshold then becomes the voltage at which 15% of the measured runtime remains.

Provisional table:

| Millivolts | 3300 | 3500 | 3600 | 3700 | 3750 | 3800 | 3850 | 3900 | 4000 | 4100 | 4200 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Percent | 0 | 5 | 10 | 25 | 40 | 50 | 60 | 70 | 80 | 90 | 100 |

## Alternatives considered

| Option | Why not |
| --- | --- |
| No per-board correction | Leaves board-to-board divider and ADC errors larger than 0.05 V |
| Correction in the firmware image | Needs a different image per tracker; `fl_keys` already holds per-device data |
| Percentage computed on the Pi | `STATUS` already carries millivolts, but the tracker's own low-battery warning needs the mapping locally |

## Consequences

- Every tracker runs the same image, and its correction travels with its keys.
- The table is replaced, with its source run cited here, after the battery-life milestone.

## Departures

- The plan stored the mapping in `constants.json`.
  It lives in the firmware instead, because only the tracker uses it and `STATUS` carries millivolts, so remeasuring it never changes the wire contract.
- The plan used the nominal ratio 4.9; 5.12 keeps uncorrected readings within about 1% instead of 4.5% low.

## Verified by

- Phase 2: `firmware/common/test/p2_battery.c`: `test_percentage_at_and_beyond_the_edges`, `test_percentage_at_table_points_and_between`, `test_table_is_monotonic_and_percentage_never_decreases`, `test_low_battery_threshold`, `test_divider_and_identity_correction`, `test_two_point_correction_reproduces_the_meter`, `test_correction_rejects_bad_points`, `test_correction_clamps`.
- Phase 2: `commandpost/tests/bench/test_bench.py::test_each_criterion_fails_on_its_own` for the `battery` criteria.
- CI: the Firmware host tests job.
- Phase 2 bench: `tools/bench/battery.py`: within 50 mV of a meter at three supply voltages and on the pack.
