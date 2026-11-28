"""pytest plugin that records every test's outcome with its req, decision, and phase markers.

Loaded by the test-report generator with `-p pytest_markers --fl-report-json <path>`; it does
nothing unless that option is given.
"""

import json
from pathlib import Path
from typing import Any

import pytest

_RESULTS: dict[str, dict[str, Any]] = {}
_RANK = {"passed": 0, "skipped": 1, "failed": 2, "error": 3}


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption("--fl-report-json", default=None, help="write outcomes and markers as JSON")


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        _RESULTS[item.nodeid] = {
            "outcome": "not run",
            "req": sorted({str(m.args[0]) for m in item.iter_markers("req")}),
            "decision": sorted({str(m.args[0]) for m in item.iter_markers("decision")}),
            "phase": sorted({m.name for m in item.iter_markers() if m.name.startswith("phase")}),
        }


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    entry = _RESULTS.get(report.nodeid)
    if entry is None:
        return
    if report.when == "call" or report.outcome != "passed":
        outcome = report.outcome
        if report.when != "call" and report.outcome == "failed":
            outcome = "error"
        current = entry["outcome"]
        if current == "not run" or _RANK[outcome] >= _RANK.get(current, 0):
            entry["outcome"] = outcome
        if report.outcome == "failed":
            entry["message"] = report.longreprtext.strip().splitlines()[-1:] or [""]


def pytest_sessionfinish(session: pytest.Session) -> None:
    path = session.config.getoption("--fl-report-json")
    if path:
        Path(path).write_text(json.dumps(_RESULTS, indent=2, sort_keys=True) + "\n")
