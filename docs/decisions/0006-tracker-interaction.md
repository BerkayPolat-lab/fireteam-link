# 0006: Tracker interaction (cancel input, message presentation, man-down rearming)

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Radio and firmware plan, section 8 (D5)](../phase1-radio-firmware-plan.md#8-d5-cancel-input-message-presentation-and-man-down-rearming)
- **Answers:** "motion thresholds", "cancel input", "tracker message presentation", "man-down rearming behavior"

## Context

The Wireless Tracker V2 has an onboard user button and a small color TFT; the SOS button and the buzzer are external parts.
The proposal fixes man-down detection as impact, orientation change, 30 s of stillness, then a 15 s buzzer countdown, and defines a command acknowledgment as "the tracker accepted it".
It leaves open how the wearer cancels, how messages are shown, how man-down rearms, and the motion thresholds.

## Decision

**Inputs** ([spec 9.1](../../protocol/spec.md#91-inputs)).

- SOS: a guarded external button held 1.5 s sends `SOS` and confirms with a long tone; holds fire when the threshold is reached, not on release.
- User button, short press during a countdown: cancels the countdown.
- User button, short press otherwise: re-shows the last received message.
- User button held 3 s while SOS or man-down is active: the wearer clears the alarm ("I am OK"), which sends an immediate `STATUS` without the active flag; if both are active, both clear.
- An SOS hold during a countdown ends the countdown and sends `SOS`.
- Buttons use the reference example's pattern: IRAM ISR sets a flag, a task polls every 10 ms, debounces 20 ms, and trusts the level.

**Message presentation** ([spec 9.2](../../protocol/spec.md#92-message-presentation)).

- A new `COMMAND` is acknowledged immediately on acceptance, then announced with two short chirps and shown for 30 s.
- The last 5 messages stay in RAM.
- Display priority: man-down countdown, active alarm, new message, idle status; a message that arrives during a countdown waits until it ends.
- LVGL runs through `esp_lvgl_port`, text is formatted with `snprintf`, and every LVGL call is inside `lvgl_port_lock`.

**Man-down rearming and the state transition table** ([spec 9.3](../../protocol/spec.md#93-state-transition-table)).

- The SOS machine (rows S1 to S6) and the man-down machine (rows M1 to M18) are written as one transition table, which is the D5 deliverable; every row becomes a Phase 3 firmware test.
- `ALARM_ACTIVE` is latched: movement never clears it, because a casualty may be carried.
- Only the wearer's 3 s hold clears it, followed by a 10 s `COOL_DOWN` in which an impact does not re-trigger.
- Operators never clear alerts on the dashboard ([0015](0015-sqlite-schema.md)).
- While `IMU_FAULT` is set (25 failed reads, also bounded by elapsed time), detection stays in `MONITORING` and the flag reaches the Pi in every `STATUS`.

**Motion thresholds** ([spec 9.4](../../protocol/spec.md#94-man-down-detector)), provisional until Phase 11:

| Parameter | Starting value | Constant |
| --- | --- | --- |
| Impact | Peak acceleration magnitude of at least 2.5 g | `impact_threshold_mg` 2500 |
| Orientation change | At least 60° between the 1 s mean gravity vector before and the 2 s mean after | `orientation_change_deg` 60 |
| Stillness | Acceleration deviation below 0.05 g and rotation below 10 °/s for 30 s | `stillness_accel_std_mg` 50 |
| Moving | GNSS speed above 0.7 m/s, or acceleration deviation above 0.08 g over 5 s | `moving_speed_cms` 70, `moving_accel_std_mg` 80 |
| Still | Both false for 20 s | `still_hold_ms` 20000 |

**I2C driver.** The tracker keeps `espressif/mpu6050` on the legacy I2C driver, contained in `i2c_bus.c`, and CI fails if the tracker ELF defines `i2c_acquire_bus_handle`, which would make the image abort at boot.

## Alternatives considered

| Aspect | Two buttons, display, latched alarm (chosen) | One button, buzzer-only presets, auto-rearm |
| --- | --- | --- |
| Accidental SOS or cancel | Separate controls | Overloaded gestures can be misread |
| Message expressiveness | Free text up to 48 characters | A handful of fixed meanings |
| False clearing of man-down | Only by deliberate wearer action | A carried casualty clears their own alarm |
| Alarm fatigue | The wearer must clear a false alarm | Clears itself |
| Footprint | LVGL and draw buffers in RAM | Smallest image |

Polled flags and a fixed-period IMU task were chosen over task notifications and a data-ready interrupt, which need an extra GPIO and are harder to debug; the cost is at most 10 ms of button latency.
A hand-written MPU-6050 driver on the new `i2c_master` API was rejected because it replaces a component the proposal lists.

## Consequences

- The wearer, not the operator, ends every SOS and man-down alert.
- A false man-down needs a deliberate 3 s hold to clear, and a second fall within 10 s of clearing is missed.
- Every other I2C peripheral on the tracker needs a legacy-API driver until the component moves to the new driver.

## Departures

- Detector thresholds are stored as integers in `protocol/constants.json` (2500 mg, 50 mg, 80 mg, 70 cm/s) instead of the plan's decimal g and m/s values; the values are unchanged.
- The plan drew the man-down machine as a diagram; the spec's table adds the SOS machine and the `IMU_FAULT` rows the diagram implied, so every state has an exit.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_man_down_table.py::test_table_covers_both_machines_and_every_plan_state`
- Phase 1: `commandpost/tests/protocol/test_man_down_table.py::test_every_row_is_reachable`
- Phase 1: `commandpost/tests/protocol/test_man_down_table.py::test_every_state_has_an_exit`
- Phase 1: `commandpost/tests/protocol/test_man_down_table.py::test_plan_behaviors_are_rows`
- Phase 1: `commandpost/tests/protocol/test_constants.py::test_python_reference_matches_constants` (detector thresholds)
- Phase 1: review of [spec 9.3](../../protocol/spec.md#93-state-transition-table) against the plan.
- CI: the Command post job runs `uv run pytest --cov`, which includes the table test.
- CI: the Firmware job fails if the tracker ELF defines `i2c_acquire_bus_handle` (radio plan section 8).
- Phase 3 bench: one host test per table row, fed with recorded `fl_imu_sample_t` streams.
- Phase 3 bench: debounce, hold timing, `IMU_FAULT` with an unplugged sensor, and display priority.
- Phase 11 bench: detector thresholds tuned against recorded falls and daily activity.
