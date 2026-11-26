---
name: test-report
description: Build or refresh a Fireteam Link phase test report that compares the code with that phase's milestones in docs/plan.md, using tools/test-report/run.sh. Use when the user asks for a test report, a gate report, a plan-conformance check, or to verify that a phase's code matches its plan, or invokes /test-report with a phase number.
---

# Test report for a plan phase

The report generator is `tools/test-report/run.sh <phase>`; read `tools/test-report/README.md` for how it works.
It writes `docs/test-reports/phase-<n>.md` from `docs/test-reports/requirements/phase-<n>.toml` and the pytest markers `req` and `decision`.
The argument is the phase number; if none is given, ask which phase, or use the first phase in `docs/plan.md` with unticked milestones when the context makes it clear.

## 1. Make sure the requirements file matches the plan

1. Read the phase in `docs/plan.md`, its gate, and any plan files it points to (for example `docs/phase1-*.md`).
2. If `docs/test-reports/requirements/phase-<n>.toml` does not exist, create it from `phase-1.toml`:
   - one `[[requirement]]` per milestone, numbered `P<n>-R01` onward in plan order, with `plan` quoting the milestone and `expect` quoting its **Test** line word for word;
   - `decisions` listing the decision records in `docs/decisions/` the milestone produces or depends on;
   - `checks` naming the `[[check]]` commands that verify it, and `later` for bench or later-phase checks the plan defers;
   - one `[[gate]]` per gate item, numbered `P<n>-G1` onward, with the gate report itself as the last one;
   - `[[check]]` entries reusing the commands documented in the component `CLAUDE.md` files.
3. If the file exists, compare it with the plan and update any milestone or **Test** text that changed.

## 2. Make sure every requirement has tests

1. Run `grep -rn 'req("P<n>-' commandpost/tests` (and the firmware and dashboard test folders when the phase has tests there).
2. Every requirement needs at least one test carrying `@pytest.mark.req("P<n>-Rxx")`, and every test of the phase needs `@pytest.mark.phase<n>`.
3. A test must check the behavior the plan's **Test** line describes, not only that a file exists.
   Read the plan text and the code, and write or fix tests until each expectation is covered.
4. Never weaken a test or the requirements file to make the report pass.
   If the code and the plan disagree, fix the code; if the plan is wrong (for example, an arithmetic error), record the departure in the matching decision record, add a `[[deviation]]` entry, and tell the user.

## 3. Run the report

```sh
tools/test-report/run.sh <n>
```

- Open `docs/test-reports/phase-<n>.md` and read the Gaps section, every Fail, and every Incomplete.
- Fix failures at their cause, following the repository's rule to reproduce a bug before fixing it, then run the report again.
- A check that is not run because a tool is missing (ESP-IDF, Chromium, gh) is acceptable on a teammate's machine, but before a gate is ticked, run it where every check can run.
- The `ci` check only reports for a pushed commit with a clean working tree; after the PR's CI finishes, run the report again on that commit so the committed report shows CI green.
- Raw logs are in `build/test-report/phase-<n>/`.

## 4. Finish

- The report is generated: never edit `docs/test-reports/phase-<n>.md` by hand.
  Commit it together with the requirements file and any test changes.
- Tick a milestone in `docs/plan.md` only when its requirement passes, and tick the gate items only when every gate item passes.
- Tell the user the result per requirement, every departure from the plan, and every check that could not run, with the reason.
