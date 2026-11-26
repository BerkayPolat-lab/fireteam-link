# 0022: Firmware structure and host tests

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B2](../phase2-hardware-bringup-plan.md#b2-bring-up-code-in-the-final-firmware-structure)
- **Answers:** "Where the bring-up code lives, and how its portable logic is tested without hardware"

## Context

Phase 2 writes the drivers that Phase 3 builds the tracker firmware on, and the gateway modem that Phase 4 extends.
Parsing, unit conversion, debounce, framing, and the battery mapping decide whether the hardware's data is right, and they can be tested exhaustively only off the board.
The firmware also needs the wire constants of [`protocol/constants.json`](../../protocol/constants.json) without depending on Python at build time.

## Decision

- Portable C11 with no ESP-IDF dependency lives in [`firmware/common/`](../../firmware/common/), as one component used by both boards and as a static library for the host:
  `framing`, `nmea`, `imu_convert`, `battery`, `debounce`, `buzzer_patterns`, `bench_packet`, and `rand`.
- Board-specific drivers live in each project's `main/`; code shared by both boards that needs ESP-IDF lives in [`firmware/components/`](../../firmware/components/): `fl_radio` (RadioLib, [decision 0028](0028-radio.md)) and `fl_health` ([decision 0030](0030-health.md)).
- `firmware/common/include/fl/constants.h` is generated from `constants.json` by `python -m fireteam_link.protocol.c_header` and committed, so the firmware builds without Python.
  Every constant `section.name` becomes `FL_SECTION_NAME`; CI fails if the committed header is out of date.
- Host tests are Unity suites named `p2_*` in [`firmware/common/test/`](../../firmware/common/test/), built with CMake and run by CTest, with AddressSanitizer and UndefinedBehaviorSanitizer on and every warning an error (`-Wall -Wextra -Wpedantic -Wshadow -Wconversion -Wsign-conversion`).
  Unity v2.6.1 and cJSON v1.7.19 are fetched at configure time and pinned by SHA-256.
- Each test case declares its requirement and decisions, and writes one JSON line per case to `$FL_TEST_RESULTS_DIR/<suite>.jsonl` in the same shape as the pytest results, so the test report links C tests to requirements exactly as it links Python tests.

## Alternatives considered

| Option | Why not |
| --- | --- |
| ESP-IDF's Unity tests on the target | Needs a board for every run, so CI could not run them |
| Linux target of ESP-IDF for host tests | Pulls the IDF build into every test run; the portable code needs none of it |
| Hand-copied constants in C | Drifts from `constants.json`; a generator plus a CI check cannot |

## Consequences

- The logic that decides fix validity, units, timing, and framing is tested on every push without hardware.
- Drivers stay thin: they move bytes and call `firmware/common`, which is where bugs are cheapest to find.
- Changing `constants.json` now needs a regenerated header in the same commit.

## Departures

None.

## Verified by

- Phase 2: `commandpost/tests/firmware/test_c_header.py::test_committed_header_is_current`
- Phase 2: `commandpost/tests/firmware/test_c_header.py::test_every_constant_has_a_macro`
- Phase 2: `commandpost/tests/firmware/test_c_header.py::test_stale_header_is_reported`
- Phase 2: the eight `p2_*` suites in `firmware/common/test/`, listed in decisions 0023 to 0031.
- CI: the Firmware host tests job builds and runs every `p2_` suite with the sanitizers; the Command post job runs the header check; the Firmware job builds both images from these components.
