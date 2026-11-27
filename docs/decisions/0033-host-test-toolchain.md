# 0033: Host test toolchain, coverage, and traceability

- **Status:** Accepted
- **Date:** 2026-11-27
- **Plan:** [Phase 3 plan, T2](../phase3-tracker-firmware-plan.md#t2-host-test-toolchain-and-traceability)
- **Answers:** "How the firmware is tested on the host and how the results reach the gate report"

## Context

[Decision 0022](0022-firmware-structure-and-host-tests.md) set up the Phase 2 host tests.
Phase 3 adds the tracker core and the shared protocol code, a coverage requirement, and C results in the gate report.

## Decision

- Host tests are CMake and CTest projects in `firmware/common/test/`, built with the host compiler, every warning as an error, AddressSanitizer, and UndefinedBehaviorSanitizer (`FL_SANITIZE`, on by default).
- The build fetches pinned releases with hash checks: Unity 2.6.1, cJSON 1.7.19, and Mbed TLS 3.6.3.
- Every suite is one executable named after its file; `p3_` selects Phase 3, and CI runs `ctest -R '^p[23]_'`.
- Suites read `protocol/test-vectors/*.json` at run time with cJSON, so the committed vectors stay the only contract.
- `FL_COVERAGE=ON` builds `firmware/common/` and `firmware/tracker/core/` with gcov instrumentation; CI fails below 90% of lines with gcovr 8.3.
- Every case is registered with `FL_TEST(fn, "P3-Rxx", "nnnn,...")`; with `FL_TEST_RESULTS_DIR` set the suites write JSON lines results that `tools/test-report/` reads next to pytest's.
- Every state-table row, relay rule, and message type is covered by name: `p3_state_table` checks that every row ID appears in the log, `p3_relay` has a case per rule, and `p3_common_vectors` opens every message type.

## Alternatives considered

| Option | Why not |
| --- | --- |
| ESP-IDF's on-target Unity runner | Needs a board and an ESP-IDF install in CI |
| A generated C copy of the vectors | A second copy that could drift from the JSON |
| No coverage floor | Untested branches in the receive path would go unnoticed |

## Consequences

- Every pull request runs all vectors and every behavior test under the sanitizers on Linux, without ESP-IDF.
- Line coverage measured at about 95% when this record was written.
- A new suite must be registered in `CMakeLists.txt`; a test checks that none is forgotten.

## Departures

None.

## Verified by

- Phase 3: `commandpost/tests/firmware/test_host_tests.py::test_every_suite_file_is_built_and_registered`
- Phase 3: `commandpost/tests/firmware/test_host_tests.py::test_ci_runs_every_suite_with_sanitizers_and_the_coverage_floor`
- Phase 3: `commandpost/tests/firmware/test_host_tests.py::test_every_c_test_names_its_requirement_and_existing_decisions`
- CI: the Firmware host tests job (Test and Coverage steps).
- Phase 3 gate: `tools/test-report/run.sh 3` lists the C cases with their requirements.
