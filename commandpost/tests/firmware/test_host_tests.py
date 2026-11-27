"""The firmware host tests are complete, traceable, and run by CI (decisions 0032 and 0033)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
CMAKE = REPO / "firmware/common/test/CMakeLists.txt"
CI = REPO / ".github/workflows/ci.yml"
CORE = REPO / "firmware/tracker/core"
SUITE_DIRS = (REPO / "firmware/common/test", CORE / "test")
FL_TEST = re.compile(r'FL_TEST\((\w+), (REQ|"[^"]*"), (DEC|"[^"]*")\)')

pytestmark = [pytest.mark.phase3, pytest.mark.req("P3-R11")]


def suites() -> list[Path]:
    return sorted(p for d in SUITE_DIRS for p in d.glob("p[0-9]_*.c"))


@pytest.mark.decision("0033")
def test_every_suite_file_is_built_and_registered() -> None:
    cmake = CMAKE.read_text()
    registered = set(re.findall(r"\b(p[23]_\w+)\b", cmake))
    assert {p.stem for p in suites()} <= registered


@pytest.mark.decision("0033")
def test_ci_runs_every_suite_with_sanitizers_and_the_coverage_floor() -> None:
    ci = CI.read_text()
    assert "ctest --test-dir build/host-tests -R '^p[23]_'" in ci
    assert "-DFL_COVERAGE=ON" in ci
    assert "--fail-under-line 90" in ci
    assert "--filter firmware/common/src/" in ci
    assert "--filter firmware/tracker/core/src/" in ci
    cmake = CMAKE.read_text()
    assert re.search(r'option\(FL_SANITIZE "[^"]*" ON\)', cmake)
    assert "-fsanitize=address,undefined" in cmake


@pytest.mark.decision("0033")
def test_every_c_test_names_its_requirement_and_existing_decisions() -> None:
    records = {p.name[:4] for p in (REPO / "docs/decisions").glob("[0-9][0-9][0-9][0-9]-*.md")}
    for path in suites():
        text = path.read_text()
        defines = dict(re.findall(r'#define (REQ|DEC) "([^"]*)"', text))
        cases = FL_TEST.findall(text)
        assert cases, path.name
        for name, req, dec in cases:
            req_id = defines["REQ"] if req == "REQ" else req.strip('"')
            decisions = (defines["DEC"] if dec == "DEC" else dec.strip('"')).split(",")
            phase = path.name[1]
            assert re.fullmatch(rf"P{phase}-(R\d\d|G\d)", req_id), (path.name, name)
            assert set(decisions) <= records, (path.name, name, decisions)


@pytest.mark.decision("0032")
def test_the_tracker_core_is_portable_c() -> None:
    forbidden = re.compile(r'#include [<"](esp_|freertos/|driver/|RadioLib|sdkconfig|nvs)')
    sources = list((CORE / "src").glob("*.c")) + list((CORE / "include").rglob("*.h"))
    assert sources
    for path in sources:
        for line in path.read_text().splitlines():
            assert not forbidden.match(line), f"{path.name}: {line}"
    cmake = (CORE / "CMakeLists.txt").read_text()
    assert "REQUIRES common)" in cmake  # nothing from ESP-IDF on the board either
