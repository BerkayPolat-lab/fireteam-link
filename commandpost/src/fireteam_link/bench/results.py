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
RESULTS_DIR = REPO / "docs/test-reports/bench/phase-2"
SCHEMA_VERSION = 1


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


def result_path(check: str, results_dir: Path = RESULTS_DIR) -> Path:
    return results_dir / f"{check}.json"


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


def write_result(result: dict[str, Any], results_dir: Path = RESULTS_DIR) -> Path:
    results_dir.mkdir(parents=True, exist_ok=True)
    path = result_path(result["check"], results_dir)
    path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    return path


def load_result(check: str, results_dir: Path = RESULTS_DIR) -> dict[str, Any] | None:
    path = result_path(check, results_dir)
    if not path.exists():
        return None
    data: dict[str, Any] = json.loads(path.read_text())
    return data
