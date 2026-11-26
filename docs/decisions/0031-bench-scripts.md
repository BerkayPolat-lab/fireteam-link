# 0031: Bench scripts with recorded, re-checked results

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B11](../phase2-hardware-bringup-plan.md#b11-bench-scripts-with-recorded-results)
- **Answers:** "How hardware checks are run, recorded, and reported in the gate report"

## Context

Most Phase 2 milestones can only be proven on hardware.
[`plan.md`](../plan.md#phase-2-hardware-bring-up) runs bench checks "separately with the scripts in `tools/bench/`" and records them in the gate report.
A handwritten pass cannot be audited, and a typed verdict can be wrong.

## Decision

- Each bench check is a Python script in [`tools/bench/`](../../tools/bench/README.md), run from the command-post environment.
  The scripts drive the tracker through its bench console and the gateway through its frames.
  Checks done by hand (the LiPo pack and the wiring rebuild) are recorded with `record.py`.
- The shared code is the package `fireteam_link.bench`:
  - `packets`: the plain 45-byte bench packet the Phase 2 firmware sends, identical to `fl/bench_packet.h`.
    It starts with `FLB2`, so it is never mistaken for a protocol packet, and has the airtime of an encrypted `STATUS`.
  - `records`: the `@{...}` JSON records both boards emit.
  - `link`: the tracker console and the gateway's framed link.
  - `criteria`: the pass criteria of every check, each traced to its milestone or decision.
  - `results` and `verify`: the result files and their re-check.
- Each run writes `docs/test-reports/bench/phase-2/<check>.json` with the raw measurements, the boards, the firmware commit, the operator, the criteria, the verdict, and the reasons for a failure.
- `python -m fireteam_link.bench.verify <check>` re-judges a result from its raw measurements.
  It exits 0 on a pass, 1 on a failure or a recorded verdict that the measurements do not support, and 77 when no result is recorded, which the test report shows as not run.
- `docs/test-reports/requirements/phase-2.toml` links each requirement to its host tests and its bench check, and `tools/test-report/run.sh 2` writes `docs/test-reports/phase-2.md`.
- `tools/bench/smoke.py` is the 5 minute version of the gate run with the same criteria ([decision 0030](0030-health.md)).

## Alternatives considered

| Option | Why not |
| --- | --- |
| A checklist in the pull request | Cannot be re-checked or reproduced |
| Trust the verdict in the file | A mistyped or edited pass would reach the gate report |
| Send protocol packets on the bench | The encrypted protocol arrives in Phase 3; the bench packet tests the radio without it |

## Consequences

- Every bench claim in the gate report points at raw data and the script that produced it.
- Until a result is recorded the report shows the requirement as incomplete, never as passing.
- Later phases rerun `smoke.py` after every firmware change.

## Departures

None.

## Verified by

- Phase 2: `commandpost/tests/bench/test_bench.py::test_verify_recomputes_recorded_verdicts`
- Phase 2: `commandpost/tests/bench/test_bench.py::test_bench_packet_matches_the_c_encoder` and `firmware/common/test/p2_bench_packet.c`
- Phase 2: `commandpost/tests/bench/test_bench.py::test_passing_measurements_pass` and `test_each_criterion_fails_on_its_own`, for every check.
- Phase 2: `commandpost/tests/bench/test_link.py::test_tracker_console_answers_with_the_matching_record`
- CI: the Command post job runs these tests.
- Phase 2 gate: `tools/test-report/run.sh 2`.
