"""Runs a phase's tests and checks and writes its test report.

The phase's requirements file, docs/test-reports/requirements/phase-<n>.toml, lists every plan
milestone with the plan's expectation, its decision records, and the checks that verify it.
Tests are linked to requirements and decisions by their pytest markers, or, for the firmware's C
host tests, by the same fields in the JSON lines files they write (`[[native_results]]`), so the
report shows,
for every milestone, what the plan expects, which tests and checks verify it, and whether they
passed.

Usage (from the repository root): tools/test-report/run.sh <phase> [--skip CHECK] [--strict]
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
NOT_RUN_EXIT = 77

PASS, FAIL, GAP, INCOMPLETE, NOT_RUN = "PASS", "FAIL", "GAP", "INCOMPLETE", "NOT RUN"
ICON = {
    PASS: "Pass",
    FAIL: "**Fail**",
    GAP: "**Gap**",
    INCOMPLETE: "Incomplete",
    NOT_RUN: "Not run",
}


@dataclass
class CheckResult:
    id: str
    name: str
    command: str
    cwd: str
    status: str
    detail: str = ""
    output: str = ""
    show_output: bool = False


@dataclass
class Verdict:
    id: str
    status: str
    tests: dict[str, list[str]] = field(default_factory=dict)  # test function -> outcomes
    checks: list[CheckResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def outside_env() -> dict[str, str]:
    """The caller's environment without the uv virtual environment this script runs in.

    Checks run as they would in the user's shell; for example, ESP-IDF's export.sh picks its
    own Python environment from whichever python3 is first on PATH.
    """
    env = dict(os.environ)
    venv = env.pop("VIRTUAL_ENV", None)
    env.pop("UV_RUN_RECURSION_DEPTH", None)
    if venv:
        bin_dir = str(Path(venv) / "bin")
        env["PATH"] = os.pathsep.join(p for p in env["PATH"].split(os.pathsep) if p != bin_dir)
    return env


def sh(command: str, cwd: Path, env: dict[str, str] | None = None) -> tuple[int, str]:
    proc = subprocess.run(
        ["bash", "-c", command],
        cwd=cwd,
        env=env if env is not None else outside_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout


def first_line(command: str, cwd: Path = REPO) -> str:
    code, out = sh(command, cwd)
    lines = out.strip().splitlines()
    return lines[0].strip() if code == 0 and lines else "not available"


def missing_requirements(requires: list[str]) -> list[str]:
    missing = []
    for req in requires:
        kind, _, value = req.partition(":")
        if kind == "cmd" and shutil.which(value) is None:
            missing.append(f"`{value}` is not on PATH")
        elif kind == "file":
            _, expanded = sh(f'printf %s "{value}"', REPO)
            path = Path(expanded)
            if not (path if path.is_absolute() else REPO / path).exists():
                missing.append(f"`{value}` does not exist")
    return missing


def run_check(spec: dict[str, Any], skip: set[str], log_dir: Path) -> CheckResult:
    result = CheckResult(
        id=spec["id"],
        name=spec["name"],
        command=spec["command"],
        cwd=spec.get("cwd", "."),
        status=NOT_RUN,
        show_output=spec.get("show_output", False),
    )
    if spec["id"] in skip:
        result.detail = "skipped with --skip"
        return result
    missing = missing_requirements(spec.get("requires", []))
    if missing:
        result.detail = "; ".join(missing)
        return result
    print(f"  check {spec['id']} ...", end="", flush=True)
    code, out = sh(spec["command"], REPO / result.cwd)
    (log_dir / f"{spec['id']}.log").write_text(out)
    result.output = out.rstrip()
    tail = [line for line in out.strip().splitlines() if line.strip()][-1:]
    if code == 0:
        result.status = PASS
    elif code == NOT_RUN_EXIT:
        result.detail = tail[0] if tail else "not run"
    else:
        result.status = FAIL
        result.detail = f"exit {code}: {tail[0] if tail else 'no output'}"
    print(f" {result.status}")
    return result


def run_pytest(cfg: dict[str, Any], log_dir: Path) -> dict[str, dict[str, Any]]:
    out_json = log_dir / "pytest.json"
    env = outside_env()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(HERE), env.get("PYTHONPATH", "")]))
    args = " ".join(cfg.get("pytest_args", []))
    command = (
        f"uv run pytest {args} -p pytest_markers --fl-report-json {out_json} -p no:cacheprovider -q"
    )
    print(f"  pytest {args} ...", end="", flush=True)
    code, out = sh(command, REPO / cfg["pytest_dir"], env)
    (log_dir / "pytest.log").write_text(out)
    summary = out.strip().splitlines()[-1] if out.strip() else ""
    print(f" {summary}")
    if not out_json.exists():
        sys.exit(f"pytest did not run (exit {code}); see {log_dir / 'pytest.log'}")
    results: dict[str, dict[str, Any]] = json.loads(out_json.read_text())
    return results


def load_native_results(
    cfg: dict[str, Any], checks: dict[str, CheckResult]
) -> dict[str, dict[str, Any]]:
    """Per-test results the firmware host tests wrote, in the same shape as the pytest results.

    Each `[[native_results]]` entry names the check that produces the files; its files are read
    only when that check ran in this invocation, so stale results are never reported.
    """
    results: dict[str, dict[str, Any]] = {}
    for spec in cfg.get("native_results", []):
        if checks[spec["check"]].status == NOT_RUN:
            continue
        for path in sorted((REPO / spec["dir"]).glob("*.jsonl")):
            for line in path.read_text().splitlines():
                entry = json.loads(line)
                results[entry["nodeid"]] = {
                    "outcome": entry["outcome"],
                    "req": sorted(entry.get("req", [])),
                    "decision": sorted(entry.get("decision", [])),
                    "phase": sorted(entry.get("phase", [])),
                }
    return results


def function_of(nodeid: str) -> str:
    return re.sub(r"\[.*\]$", "", nodeid)


def group_tests(results: dict[str, dict[str, Any]], key: str) -> dict[str, dict[str, list[str]]]:
    """{marker value: {test function: [outcome per case]}}."""
    groups: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for nodeid, entry in sorted(results.items()):
        for value in entry[key]:
            groups[value][function_of(nodeid)].append(entry["outcome"])
    return groups


def verdict_for(
    item_id: str,
    tests: dict[str, list[str]],
    checks: list[CheckResult],
    *,
    tests_required: bool,
) -> Verdict:
    v = Verdict(item_id, PASS, tests=tests, checks=checks)
    outcomes = [o for cases in tests.values() for o in cases]
    if any(o in ("failed", "error") for o in outcomes) or any(c.status == FAIL for c in checks):
        v.status = FAIL
    elif tests_required and not outcomes and any(c.status == NOT_RUN for c in checks):
        v.status = INCOMPLETE
        v.notes.append("No test results: a linked check did not run here.")
    elif tests_required and not outcomes:
        v.status = GAP
        v.notes.append("No test carries this requirement's marker.")
    elif not outcomes and not checks:
        v.status = GAP
    elif any(o in ("not run", "skipped") for o in outcomes) or any(
        c.status == NOT_RUN for c in checks
    ):
        v.status = INCOMPLETE
    return v


def sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.)])\s+(?=[A-Z`])", text.strip())


def outcome_summary(cases: list[str]) -> str:
    counts: dict[str, int] = defaultdict(int)
    for o in cases:
        counts[o] += 1
    parts = [f"{n} {o}" for o, n in sorted(counts.items())]
    return ", ".join(parts)


def environment() -> list[tuple[str, str]]:
    commit = first_line("git rev-parse HEAD")
    dirty = sh("git status --porcelain", REPO)[1].strip()
    idf_path = os.environ.get("IDF_PATH", str(Path.home() / "esp/esp-idf"))
    idf = first_line(f'git -C "{idf_path}" describe --tags 2>/dev/null')
    return [
        ("Commit", f"`{commit[:12]}`" + (" with uncommitted changes" if dirty else "")),
        ("Branch", f"`{first_line('git branch --show-current')}`"),
        ("Generated (UTC)", dt.datetime.now(dt.UTC).strftime("%Y-%m-%d %H:%M")),
        ("Host", f"{platform.system()} {platform.release()} ({platform.machine()})"),
        ("Python (command post)", first_line("uv run python --version", REPO / "commandpost")),
        ("uv", first_line("uv --version")),
        ("Node", first_line("node --version")),
        ("ESP-IDF", idf),
    ]


def anchor(text: str) -> str:
    text = re.sub(r"[`*_]", "", text.strip().lower())
    return re.sub(r"[^\w\- ]", "", text).replace(" ", "-")


def render(
    cfg: dict[str, Any],
    env_rows: list[tuple[str, str]],
    reqs: list[Verdict],
    gates: list[Verdict],
    decisions: list[Verdict],
    checks: dict[str, CheckResult],
    unknown: dict[str, list[str]],
    argv: str,
) -> str:
    phase = cfg["phase"]
    req_cfg = {r["id"]: r for r in cfg["requirement"]}
    gate_cfg = {g["id"]: g for g in cfg.get("gate", [])}
    plan_link = os.path.relpath(REPO / cfg["plan"].split("#")[0], REPO / Path(cfg["report"]).parent)
    plan_link += "#" + cfg["plan"].split("#")[1] if "#" in cfg["plan"] else ""
    req_file = f"requirements/phase-{phase}.toml"
    out: list[str] = [f"# Phase {phase} test report: {cfg['title']}", ""]
    out += [
        f"This report compares the code with every Phase {phase} milestone in"
        f" [the plan]({plan_link}).",
        f"It is generated by `tools/test-report/run.sh {phase}` from [`{req_file}`]({req_file});"
        " do not edit it by hand.",
        "Rerunning the command on the same commit reproduces every result below;"
        " only the run details change.",
        "",
        "## Run",
        "",
        "| Item | Value |",
        "| --- | --- |",
    ]
    out += [f"| {k} | {v} |" for k, v in env_rows]
    out += [f"| Command | `{argv}` |", ""]

    counts: dict[str, int] = defaultdict(int)
    for v in reqs + gates:
        counts[v.status] += 1
    total_tests = sum(len(c) for v in reqs for c in v.tests.values())
    out += [
        "## Summary",
        "",
        "| Result | Requirements and gate items |",
        "| --- | --- |",
    ]
    out += [f"| {ICON[s]} | {counts[s]} |" for s in (PASS, FAIL, GAP, INCOMPLETE) if counts[s]]
    out += [
        "",
        f"The requirement tests ran {total_tests} test cases.",
        "Pass means every linked test and check passed.",
        "Incomplete means nothing failed but a linked check could not run on this machine;"
        " the check table says why.",
        "Gap means the plan expects evidence that does not exist.",
        "",
        "## Requirements",
        "",
        "| ID | Milestone | Decisions | Tests | Checks | Result |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for v in reqs:
        r = req_cfg[v.id]
        cases = [o for c in v.tests.values() for o in c]
        passed = sum(o == "passed" for o in cases)
        decs = ", ".join(r.get("decisions", []))
        chk = ", ".join(f"`{c.id}`" for c in v.checks) or "None"
        title = sentences(r["plan"])[0]
        out.append(
            row(
                f"[{v.id}](#{anchor(v.id)})",
                title,
                decs,
                f"{passed}/{len(cases)}",
                chk,
                ICON[v.status],
            )
        )
    out += ["", "## Gate", "", "| ID | Item | Result |", "| --- | --- | --- |"]
    for v in gates:
        out.append(
            row(f"[{v.id}](#{anchor(v.id)})", sentences(gate_cfg[v.id]["plan"])[0], ICON[v.status])
        )
    out.append("")

    out += ["## Requirement details", ""]
    for v in reqs:
        r = req_cfg[v.id]
        out += [f"### {v.id}", ""]
        out += [f"- **Area:** {r['area']}", f"- **Result:** {ICON[v.status]}"]
        if r.get("decisions"):
            links = [decision_link(d, cfg) for d in r["decisions"]]
            out.append(f"- **Decisions:** {', '.join(links)}")
        out += ["", "Plan milestone:", ""]
        out += [f"> {s}" for s in sentences(r["plan"])]
        out += ["", "Plan expectation:", ""]
        out += [f"> {s}" for s in sentences(r["expect"])]
        out += ["", "Evidence:", ""]
        start = len(out)
        for fn, cases in v.tests.items():
            out.append(f"- Test `{fn}`: {outcome_summary(cases)}.")
        for c in v.checks:
            detail = f" ({c.detail})" if c.detail else ""
            out.append(f"- Check `{c.id}`, {c.name.lower()}: {ICON[c.status]}{detail}.")
        out += [f"- {n}" for n in v.notes]
        for later in r.get("later", []):
            out.append(f"- Verified later, {later[0].lower() + later[1:]}")
        if len(out) == start:
            out.append("- None: no test, check, or document is linked yet.")
        out.append("")

    out += ["## Gate details", ""]
    for v in gates:
        g = gate_cfg[v.id]
        out += [f"### {v.id}", "", f"- **Result:** {ICON[v.status]}", "", "Plan item:", ""]
        out += [f"> {s}" for s in sentences(g["plan"])]
        out += ["", "Evidence:", ""]
        start = len(out)
        if g.get("evidence"):
            rel = os.path.relpath(REPO / g["evidence"], REPO / Path(cfg["report"]).parent)
            out.append(f"- Document [`{g['evidence']}`]({rel}).")
        for fn, cases in v.tests.items():
            out.append(f"- Test `{fn}`: {outcome_summary(cases)}.")
        for c in v.checks:
            detail = f" ({c.detail})" if c.detail else ""
            out.append(f"- Check `{c.id}`: {ICON[c.status]}{detail}.")
        out += [f"- {n}" for n in v.notes]
        if len(out) == start:
            out.append("- None: no test, check, or document is linked yet.")
        out.append("")

    out += [
        "## Decision coverage",
        "",
        "Every decision record must be verified by at least one passing test"
        " that carries its `decision` marker.",
        "",
        "| Decision | Test functions | Test cases passed | Result |",
        "| --- | --- | --- | --- |",
    ]
    for v in decisions:
        cases = [o for c in v.tests.values() for o in c]
        passed = sum(o == "passed" for o in cases)
        out.append(
            row(
                decision_link(v.id, cfg),
                str(len(v.tests)),
                f"{passed}/{len(cases)}",
                ICON[v.status],
            )
        )
    out.append("")

    out += [
        "## Checks",
        "",
        "| Check | Command | Directory | Result | Note |",
        "| --- | --- | --- | --- | --- |",
    ]
    for c in checks.values():
        cmd = c.command.replace("|", "\\|")
        if len(cmd) > 90:
            cmd = cmd[:87] + "..."
        note = c.detail.replace("|", "\\|") or "None"
        out.append(f"| `{c.id}` | `{cmd}` | `{c.cwd}` | {ICON[c.status]} | {note} |")
    out.append("")

    measured = [c for c in checks.values() if c.show_output and c.output]
    measurements = cfg.get("measurement", [])
    if measured or measurements:
        out += ["## Measurements", ""]
        for c in measured:
            out += [f"### {c.name}", "", f"Output of `{c.command}` in `{c.cwd}`:", "", "```text"]
            out += c.output.splitlines()
            out += ["```", ""]
        for m in measurements:
            path = REPO / m["file"]
            out += [f"### {m['title']}", ""]
            if path.exists():
                out += [f"Written by the {m['requirement']} tests to `{m['file']}`:", "", "```json"]
                out += path.read_text().rstrip().splitlines()
                out += ["```", ""]
            else:
                out += [f"`{m['file']}` was not written; run the {m['requirement']} tests.", ""]

    deviations = cfg.get("deviation", [])
    if deviations:
        out += [
            "## Departures from the plan",
            "",
            "Each departure is recorded with its reason in the decision record.",
            "",
            "| Requirement | Decision | Plan | Implemented | Reason |",
            "| --- | --- | --- | --- | --- |",
        ]
        for d in deviations:
            out.append(
                row(
                    d["requirement"],
                    decision_link(d["decision"], cfg),
                    d["plan"],
                    d["implemented"],
                    d["reason"],
                )
            )
        out.append("")

    out += ["## Gaps", ""]
    gaps = [
        f"{v.id}: {ICON[v.status]}." for v in reqs + gates + decisions if v.status in (FAIL, GAP)
    ]
    gaps += [
        f"Test `{fn}` names requirement `{rid}`, which is not in `{req_file}`."
        for rid, fns in unknown.items()
        for fn in fns
    ]
    if gaps:
        out += [f"- {g}" for g in gaps]
    else:
        out.append(
            "None: every requirement, gate item, and decision has passing evidence"
            " or a check that could not run here."
        )
    out += [
        "",
        "## Reproduce",
        "",
        "From the repository root, after the one-time setup in"
        " [`tools/test-report/README.md`](../../tools/test-report/README.md):",
        "",
        "```sh",
        f"tools/test-report/run.sh {phase}",
        "```",
        "",
        "Raw logs for every check and the per-test results are written to"
        f" `build/test-report/phase-{phase}/`.",
        "",
    ]
    return "\n".join(out)


def row(*cells: str) -> str:
    return "| " + " | ".join(cells) + " |"


def decision_link(number: str, cfg: dict[str, Any]) -> str:
    matches = sorted((REPO / "docs/decisions").glob(f"{number}-*.md"))
    if not matches:
        return number
    rel = os.path.relpath(matches[0], REPO / Path(cfg["report"]).parent)
    return f"[{number}]({rel})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("phase", type=int, help="plan phase number")
    parser.add_argument(
        "--skip", action="append", default=[], metavar="CHECK", help="do not run this check"
    )
    parser.add_argument(
        "--strict", action="store_true", help="also fail when a check could not run"
    )
    parser.add_argument(
        "--no-write", action="store_true", help="print the report instead of writing it"
    )
    args = parser.parse_args(argv)

    cfg_path = REPO / f"docs/test-reports/requirements/phase-{args.phase}.toml"
    if not cfg_path.exists():
        sys.exit(f"no requirements file {cfg_path.relative_to(REPO)}")
    cfg = tomllib.loads(cfg_path.read_text())
    log_dir = REPO / f"build/test-report/phase-{args.phase}"
    shutil.rmtree(log_dir, ignore_errors=True)
    log_dir.mkdir(parents=True)

    print(f"Phase {args.phase} test report")
    results = run_pytest(cfg, log_dir) if "pytest_dir" in cfg else {}
    checks = {c["id"]: run_check(c, set(args.skip), log_dir) for c in cfg.get("check", [])}
    native = load_native_results(cfg, checks)
    (log_dir / "native.json").write_text(json.dumps(native, indent=2, sort_keys=True) + "\n")
    results.update(native)

    by_req = group_tests(results, "req")
    by_dec = group_tests(results, "decision")
    reqs = [
        verdict_for(
            r["id"],
            dict(by_req.get(r["id"], {})),
            [checks[c] for c in r.get("checks", [])],
            tests_required=r.get("pytest_required", True),
        )
        for r in cfg["requirement"]
    ]
    gates = []
    for g in cfg.get("gate", []):
        v = verdict_for(
            g["id"],
            dict(by_req.get(g["id"], {})),
            [checks[c] for c in g.get("checks", [])],
            tests_required=False,
        )
        evidence = g.get("evidence")
        if evidence == cfg["report"]:
            blocking = [x.id for x in reqs + gates if x.status in (FAIL, GAP)]
            v = Verdict(g["id"], FAIL if blocking else PASS)
            v.notes.append(
                "Written by this run." if not blocking else f"Blocked by {', '.join(blocking)}."
            )
        elif evidence and not (REPO / evidence).exists():
            v.status = GAP
            v.notes.append(f"`{evidence}` does not exist.")
        elif not v.tests and not v.checks and v.status == GAP:
            v.status = PASS if evidence else GAP
        gates.append(v)
    decision_ids = sorted({d for r in cfg["requirement"] for d in r.get("decisions", [])})
    decisions = [
        verdict_for(d, dict(by_dec.get(d, {})), [], tests_required=True) for d in decision_ids
    ]
    known = {r["id"] for r in cfg["requirement"]} | {g["id"] for g in cfg.get("gate", [])}
    prefix = f"P{args.phase}-"
    unknown = {
        rid: sorted(fns)
        for rid, fns in by_req.items()
        if rid.startswith(prefix) and rid not in known
    }

    command = "tools/test-report/run.sh " + " ".join(argv if argv is not None else sys.argv[1:])
    text = render(cfg, environment(), reqs, gates, decisions, checks, unknown, command.strip())
    if args.no_write:
        print(text)
    else:
        (REPO / cfg["report"]).write_text(text)
        print(f"Wrote {cfg['report']}")

    bad = [v.id for v in reqs + gates + decisions if v.status in (FAIL, GAP)]
    incomplete = [v.id for v in reqs + gates if v.status == INCOMPLETE]
    if unknown:
        bad += sorted(unknown)
    print(f"Fail or gap: {', '.join(bad) or 'none'}")
    print(f"Incomplete: {', '.join(incomplete) or 'none'}")
    if bad or (args.strict and incomplete):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
