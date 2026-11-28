# 0039: State machines keyed to the spec table, and message presentation

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T8](../phase3-tracker-firmware-plan.md#t8-state-machines-keyed-to-the-spec-table)
- **Answers:** "How the SOS and man-down machines map to the spec, and how messages and screens are presented"

## Context

[Spec section 9.3](../../protocol/spec.md#93-state-transition-table) lists every transition as a row, S1 to S6 and M1 to M18, and [decision 0006](0006-tracker-interaction.md) fixes cancel input, message presentation, and rearming.

## Decision

- The SOS and man-down machines in `core.c` take only the transitions of the spec table, and every transition logs its row ID with the machine and both states (`state` lines, [decision 0041](0041-littlefs-log.md)).
- The 3 s user hold clears SOS, man-down, or both; movement never clears a latched alarm; the cool-down ignores a second impact.
- Messages follow decision 0006: new commands are shown at once unless a countdown or an alarm is showing, in which case they wait for it to end; the last 5 are kept in RAM; any byte outside 0x20 to 0x7E shows as `?`.
- The core describes what the display should show as an `fl_screen_t` (idle, message, alarm, countdown, not provisioned, state error) with the backlight state.
  `firmware/tracker/main/display.c` draws it on the ST7735S over SPI3 from a one-slot queue, so drawing never delays the app task.
  The panel pins follow the Meshtastic V2 variant ([decision 0021](0021-pin-assignments.md)); offsets, orientation, and inversion are Kconfig options checked with `display test` on the bench console.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Free-form state handling | Review could not compare it with the spec row by row, and a missing row would go unnoticed |
| Drawing from the app task | An 8 ms SPI transfer per frame would delay radio and IMU events |

## Consequences

- A test proves every row exists and is reachable, and the gate and Phase 12 can explain every alarm and cancel from the log.

## Departures

None.

## Verified by

- Phase 3: `p3_state_table.c`, one test per row group, ending with `test_every_row_id_appears_in_the_log`
- Phase 3: `p3_sos.c::test_user_hold_clears_sos_and_reports_at_once`, `test_second_hold_continues_the_active_event`, and `test_only_a_matching_event_ack_stops_retries`
- Phase 3: `p3_commands.c::test_unprintable_bytes_are_shown_as_question_marks`, `test_message_during_a_countdown_is_shown_after_it`, `test_message_during_an_sos_is_shown_after_it_clears`, and `test_history_keeps_the_newest_messages`
- CI: the Firmware host tests job.
- Phase 3 gate: the SOS and man-down steps of `tools/bench/phase3_gate.py` check the logged rows; `display test` on the bench console checks the panel.
