# 0027: Button debounce and buzzer patterns

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B7](../phase2-hardware-bringup-plan.md#b7-buttons-on-polled-debounce-logic-and-a-passive-buzzer-on-ledc)
- **Answers:** "How button presses and holds are recognized, and what the buzzer patterns are"

## Context

[Decision 0006](0006-tracker-interaction.md) and [spec section 9.1](../../protocol/spec.md#91-inputs) fix the inputs: an SOS hold of 1.5 s, a user-button hold of 3 s, 10 ms polling, and a 20 ms debounce, with holds reported when the threshold is reached rather than on release.
The wearer must tell the buzzer patterns apart without looking.

## Decision

- The guarded SOS button is on GPIO17 and the user button on GPIO0, both with internal pull-ups, pressed when low ([decision 0021](0021-pin-assignments.md)).
- A falling edge on either only wakes the input task.
  The task then polls both buttons every 10 ms until both are released and idle again.
- [`firmware/common/src/debounce.c`](../../firmware/common/src/debounce.c) is a pure function of sampled level and time per button:
  - `PRESS` once the level has been low for 20 ms;
  - `HOLD` as soon as the hold threshold is reached while still pressed (1,500 ms for SOS, 3,000 ms for the user button);
  - `SHORT` on a release before the threshold;
  - `RELEASE` once the level has been high for 20 ms.
  Glitches shorter than 20 ms produce nothing, and timing survives the 32-bit millisecond counter wrapping.
- A passive piezo on GPIO6 is driven by LEDC timer 1, channel 1, as a 50% square wave; RadioLib's unused tone helper owns channel 0.
- Patterns are one table in [`firmware/common/src/buzzer_patterns.c`](../../firmware/common/src/buzzer_patterns.c):

| Pattern | Sound | Use |
| --- | --- | --- |
| `sos` | One 1 s tone at 2.7 kHz | SOS confirmed |
| `message` | Two 80 ms chirps at 2.7 kHz | Message received |
| `countdown` | Rising 2.0, 2.4, 2.8 kHz notes, repeated | Man-down countdown |
| `error` | Three 200 ms tones at 1.2 kHz | Error |

## Alternatives considered

| Option | Why not |
| --- | --- |
| Debounce in the interrupt handler | Timing would depend on interrupt load and could not be tested on the host |
| Hold reported on release | Delays SOS by however long the wearer keeps pressing |
| Active buzzer | One fixed tone, so the patterns could differ only in rhythm |

## Consequences

- SOS is reported 1.5 s after the press plus at most one 10 ms poll.
- Phase 3 connects the events to the SOS and man-down state machines of spec section 9.3 without changing the input layer.

## Departures

None.

## Verified by

- Phase 2: `firmware/common/test/p2_debounce.c`: `test_bounce_on_press_and_release_gives_one_press`, `test_glitch_shorter_than_debounce_is_ignored`, `test_sos_hold_reported_while_still_pressed`, `test_user_button_three_second_hold`, `test_both_buttons_together`, `test_twenty_presses_give_twenty_events`, `test_clock_wraparound`, and two more.
- Phase 2: `firmware/common/test/p2_buzzer.c`: `test_patterns_have_distinct_rhythms` and three more.
- Phase 2: `commandpost/tests/bench/test_bench.py::test_each_criterion_fails_on_its_own` for the `inputs` criteria.
- CI: the Firmware host tests job.
- Phase 2 bench: `tools/bench/inputs.py`: 20 presses per button, and a blind listening test of the four patterns.
