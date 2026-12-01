# 0032: Portable tracker core with injected ports

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T1](../phase3-tracker-firmware-plan.md#t1-portable-core-with-injected-ports)
- **Answers:** "How the tracker firmware is structured so that every behavior is tested on the host"

## Context

Phase 3 implements every behavior of [spec section 9](../../protocol/spec.md#9-tracker-interaction) and the tracker's side of the security decisions.
[`plan.md`](../plan.md#phase-3-tracker-firmware) requires host tests that replace the radio, clock, GNSS, IMU, buttons, and storage with fakes, so that timing is exact and repeatable.

## Decision

- All protocol and behavior logic is plain C11 with no ESP-IDF, FreeRTOS, or RadioLib header.
  Code shared with the gateway stays in `firmware/common/`; tracker-only logic is the component `firmware/tracker/core/`:
  - `core.c`: the status scheduler, the SOS and man-down machines, command handling, relay, the transmit queue, and log line formatting;
  - `detector.c`: the man-down detector ([decision 0038](0038-integer-detector.md));
  - `store.c`: counter, event ID, and window persistence ([decision 0037](0037-fl-state-partition.md));
  - `logfile.c`: the evaluation log files ([decision 0041](0041-littlefs-log.md)).
- The core reaches the outside world only through `fl_ports_t` in `fl_tracker/ports.h`: random words, key-value storage, the buzzer, the display, and the log sink.
- Time is an argument: every core call takes the monotonic time in milliseconds, and `fl_core_next_deadline` says when the core next needs a call.
- The radio is pulled, not called: `fl_core_next_tx` hands out at most one packet at a time and `fl_core_tx_done` reports its outcome, so the core never waits on the radio.
- `firmware/tracker/main/app.c` runs one app task that owns the `fl_core_t`.
  The inputs, IMU, radio, and health tasks only post events to its queue, and the bench console runs its calls on the app task too, so no core state is shared between tasks and the core needs no locks.
- `firmware/tracker/core/test/fakes.c` implements every port and a simulator of the app task's loop with a fake clock and an instant radio; every `p3_` core suite runs on it.

## Alternatives considered

| Option | Why not |
| --- | --- |
| Logic inside the ESP-IDF tasks | Untestable without hardware, and the radio, inputs, and scheduler would race over counters and timers |
| A clock and a radio port called by the core | The core would block or need callbacks; passing time in and pulling packets out keeps it a pure state machine |
| Locks around shared core state | More code and new failure modes, for no benefit over one owner |

## Consequences

- A host test controls every deadline and every random draw, so boundaries such as the 500 ms state-change report or the 15 s countdown are tested exactly.
- The board build and the host build compile the same core sources.
- Every input reaches the core with up to one queue hop of delay; the app task drains its queue before ticking, so a burst costs one pass.

## Departures

- The plan listed a monotonic clock and radio transmit among the ports.
  The clock became an argument of every call and the radio a pull interface, for the reasons above; the behavior the plan required is unchanged.

## Verified by

- Phase 3: `commandpost/tests/firmware/test_host_tests.py::test_the_tracker_core_is_portable_c`
- Phase 3: every `p3_` suite in `firmware/tracker/core/test/` runs the core on the host through the fakes, for example `p3_status.c::test_identity_counter_and_hop_fields`.
- CI: the Firmware host tests job runs the suites, and the Firmware (tracker) job builds the same core into the image.
- Phase 3 gate: `tools/bench/phase3_gate.py` runs the core on three trackers.
