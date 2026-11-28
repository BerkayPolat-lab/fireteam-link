"""Bench result files: one JSON document per check (decision 0031).

Every file holds the raw measurements, the boards and firmware it ran on, the criteria it was
judged against, and the verdict the script recorded. `verify` recomputes that verdict.
"""

from __future__ import annotations

import datetime as dt
import json
import subprocess
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[4]
SCHEMA_VERSION = 1


def results_dir(phase: int) -> Path:
    """Where a phase's result files live; the test report re-checks them from there."""
    return REPO / f"docs/test-reports/bench/phase-{phase}"


RESULTS_DIR = results_dir(2)


def _default_dir(check: str) -> Path:
    from fireteam_link.bench.criteria import CHECKS

    return results_dir(CHECKS[check].phase)


def firmware_commit() -> str:
    try:
        out = subprocess.run(
            ["git", "describe", "--always", "--dirty", "--abbrev=12"],
            cwd=REPO,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return "unknown"
    return out.stdout.strip()


def result_path(check: str, directory: Path | None = None) -> Path:
    return (directory or _default_dir(check)) / f"{check}.json"


def build_result(
    check: str,
    *,
    boards: dict[str, str],
    measurements: dict[str, Any],
    operator: str,
    notes: str = "",
) -> dict[str, Any]:
    """A result document with the verdict computed by the check's own criteria."""
    from fireteam_link.bench.criteria import CHECKS

    spec = CHECKS[check]
    passed, reasons = spec.evaluate(measurements)
    return {
        "schema_version": SCHEMA_VERSION,
        "check": check,
        "phase": spec.phase,
        "requirement": spec.requirement,
        "date_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "operator": operator,
        "firmware_commit": firmware_commit(),
        "boards": boards,
        "criteria": spec.criteria,
        "measurements": measurements,
        "verdict": "pass" if passed else "fail",
        "reasons": reasons,
        "notes": notes,
    }


def write_result(result: dict[str, Any], directory: Path | None = None) -> Path:
    path = result_path(result["check"], directory)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return path


def load_result(check: str, directory: Path | None = None) -> dict[str, Any] | None:
    path = result_path(check, directory)
    if not path.exists():
        return None
    data: dict[str, Any] = json.loads(path.read_text())
    return data
