"""Re-checks recorded bench results against their raw measurements.

Usage: python -m fireteam_link.bench.verify <check> [<check> ...] [--dir DIR]

Exit status: 0 when every named result exists, its recorded verdict is "pass", and the criteria
give "pass" again from the raw measurements; 77 when a result has not been recorded yet (the
test report shows that as not run); 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from fireteam_link.bench.criteria import CHECKS
from fireteam_link.bench.results import load_result

NOT_RUN = 77


def verify(check: str, results_dir: Path | None = None) -> tuple[int, str]:
    spec = CHECKS[check]
    result = load_result(check, results_dir)
    if result is None:
        script = "smoke.py --phase3" if check == "smoke_phase3" else f"{check}.py"
        return NOT_RUN, f"{check}: no result recorded yet (run tools/bench/{script})"
    if result.get("check") != check or result.get("requirement") != spec.requirement:
        return 1, f"{check}: result file names {result.get('check')}/{result.get('requirement')}"
    passed, reasons = spec.evaluate(result["measurements"])
    recomputed = "pass" if passed else "fail"
    if recomputed != result.get("verdict"):
        return 1, f"{check}: recorded {result.get('verdict')}, measurements give {recomputed}"
    if not passed:
        return 1, f"{check}: fail: {'; '.join(reasons)}"
    return 0, f"{check}: pass ({result['date_utc']}, firmware {result['firmware_commit']})"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Re-check recorded bench results.")
    parser.add_argument("checks", nargs="+", choices=sorted(CHECKS))
    parser.add_argument(
        "--dir", type=Path, default=None, help="results folder (default: the check's phase)"
    )
    args = parser.parse_args(argv)
    codes = []
    for check in args.checks:
        code, message = verify(check, args.dir)
        print(message)
        codes.append(code)
    if any(c == 1 for c in codes):
        return 1
    return NOT_RUN if any(c == NOT_RUN for c in codes) else 0


if __name__ == "__main__":
    sys.exit(main())
