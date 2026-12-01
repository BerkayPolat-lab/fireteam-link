# Test report

`run.sh` runs a plan phase's tests and checks and writes its report to `docs/test-reports/phase-<n>.md`.
The report compares the code with every milestone of that phase in [`docs/plan.md`](../../docs/plan.md): what the plan expects, which tests and checks verify it, and whether they passed.

## Run it

From the repository root:

```sh
tools/test-report/run.sh 1
```

The command syncs the command post's Python environment, runs the phase's pytest selection and every check, writes the report, and prints which requirements failed or could not be fully checked.
It takes about 20 seconds when the firmware is already built.

| Option | Effect |
| --- | --- |
| `--skip <check>` | Do not run that check, for example `--skip firmware-tracker`; it is reported as not run |
| `--strict` | Also exit with status 1 when a check could not run on this machine |
| `--no-write` | Print the report instead of writing it |

Exit status `0` means no requirement failed or lacks evidence, and `1` means at least one did.
Raw output of every check, the pytest log, and the per-test results (`pytest.json`) go to `build/test-report/phase-<n>/`, which git ignores.

## One-time setup

The report needs the same tools as development; checks whose tools are missing are reported as not run instead of failing.

| Tool | Needed for | Setup |
| --- | --- | --- |
| uv | Every Python check and the tests | See [`commandpost/CLAUDE.md`](../../commandpost/CLAUDE.md) |
| Node and npm | Dashboard checks | Install the version in `dashboard/.nvmrc`, then `npm ci` in `dashboard/`; `run.sh` switches to that version when nvm is installed |
| Chromium for Playwright | The offline basemap check | `npx playwright install chromium` in `dashboard/` |
| CMake 3.18 or newer, Ninja, and a C compiler | Firmware host tests (Phase 2 onward) | `brew install cmake ninja` on macOS, `apt install cmake ninja-build` on Linux |
| ESP-IDF v5.5 | Firmware builds and the tracker I2C check | See [`firmware/CLAUDE.md`](../../firmware/CLAUDE.md); set `IDF_PATH` if it is not in `~/esp/esp-idf` |
| GitHub CLI | The CI status check | `gh auth login` |

The CI status check only reports a result for a commit that is pushed and has no uncommitted changes, so run the report again after pushing to fill it in.

## Reproducing a report

The report records the commit, branch, and tool versions it ran with.
Check out that commit, run the same command, and compare: every result is deterministic (the simulations use fixed seeds), so only the run details at the top change.

```sh
git checkout <commit>
tools/test-report/run.sh 1
git diff docs/test-reports/phase-1.md
```

## How it works

- `docs/test-reports/requirements/phase-<n>.toml` lists the phase's requirements: one per plan milestone, with the milestone text, its expected test result, its decision records, and the checks that verify it, plus the gate items, the checks (shell commands), the departures from the plan, and measurement files to copy into the report.
- Tests link to a requirement with `@pytest.mark.req("P<n>-R<xx>")` and to a decision record with `@pytest.mark.decision("<nnnn>")`; [`pytest_markers.py`](pytest_markers.py) records every test's outcome with those markers.
- The firmware's C host tests carry the same links (`FL_TEST(fn, "P2-R01", "0023")`) and write JSON lines results when `FL_TEST_RESULTS_DIR` is set.
  A `[[native_results]]` entry in the requirements file names the check that runs them and the folder they write to; the results are merged with pytest's only when that check ran in the same invocation, so stale results are never reported.
- Bench checks (`fireteam_link.bench.verify`, from Phase 2) re-judge recorded hardware results and exit `77` until a result is recorded, which the report shows as not run.
- [`test_report.py`](test_report.py) runs pytest and the checks, then gives each requirement a result.

| Result | Meaning |
| --- | --- |
| Pass | Every linked test and check passed |
| Fail | A linked test or check failed |
| Gap | The plan expects evidence that does not exist: no test carries the requirement's marker, or a gate document is missing |
| Incomplete | Nothing failed, but a linked check could not run on this machine (for example, a bench check with no recorded result), or a linked test was skipped; also when a requirement has no test results only because the check that produces them did not run |

A check exits `0` to pass and `77` when it cannot give a result here (the [`ci_status.sh`](ci_status.sh) check does this for uncommitted work); any other status fails it.

## Adding a phase

Use the `test-report` Claude Code skill (`.claude/skills/test-report/SKILL.md`), or by hand:

1. Copy `docs/test-reports/requirements/phase-1.toml` to `phase-<n>.toml` and replace the requirements with the phase's milestones from `docs/plan.md`, numbered `P<n>-R01` onward, and its gate items `P<n>-G1` onward.
2. Mark every test with `pytest.mark.phase<n>`, `pytest.mark.req(...)`, and `pytest.mark.decision(...)` where a decision applies.
3. Run `tools/test-report/run.sh <n>` and fix every failure and gap the report lists.


For phases verified by non-pytest suites, omit `pytest_dir` and set `pytest_required = false` for each requirement verified by a named check.
Those requirements still need passing checks, or are reported as incomplete when a check could not run.
