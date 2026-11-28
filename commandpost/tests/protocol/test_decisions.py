"""Phase 1 gate: decision conformance and the SOS trace (plan.md Phase 1 gate).

Every open decision in the proposal maps to an accepted decision record, every record has the
required sections, a non-empty Verified by section, and a Departures section, and every record
is verified by at least one test marker (a pytest marker, or the DEC tag of a firmware host
test). The written SOS trace cites a spec section and a vector or schema for every step.
"""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DECISIONS = REPO / "docs/decisions"
TESTS = Path(__file__).resolve().parents[1]
HOST_TESTS = REPO / "firmware/common/test"
CORE_TESTS = REPO / "firmware/tracker/core/test"
HOST_SUITES = sorted([*HOST_TESTS.glob("p[0-9]_*.c"), *CORE_TESTS.glob("p[0-9]_*.c")])
RECORDS = sorted(DECISIONS.glob("[0-9][0-9][0-9][0-9]-*.md"))
SECTIONS = [
    "## Context",
    "## Decision",
    "## Alternatives considered",
    "## Consequences",
    "## Departures",
    "## Verified by",
]

# The "Open decisions" of docs/Fireteam_Link_Implementation_Proposal.pdf, one item each,
# so a test can match each one.
PROPOSAL_OPEN_DECISIONS = [
    "packet layout",
    "serial framing",
    "LoRa settings",
    "retry and jitter values",
    "motion thresholds",
    "cancel input",
    "tracker message presentation",
    "man-down rearming behavior",
    "per-device key provisioning",
    "nonce and counter handling across restarts",
    "replay window",
    "relay metadata protection",
    "how to order delayed position samples",
    "MQTT topics",
    "payloads and delivery settings",
    "SQLite schema",
    "HTTP routes",
    "snapshot and WebSocket synchronization",
    "local networking",
    "operator access",
    "offline basemap assets",
    "trail retention",
]

pytestmark = [pytest.mark.phase1]


def _number(path: Path) -> str:
    return path.name[:4]


def _section(text: str, heading: str) -> str:
    start = text.index(heading + "\n")
    rest = text[start + len(heading) + 1 :]
    m = re.search(r"^## ", rest, re.MULTILINE)
    return rest[: m.start()] if m else rest


def _proposal_map() -> dict[str, list[str]]:
    text = (DECISIONS / "README.md").read_text()
    table = _section(text, "## Proposal open decisions")
    rows = re.findall(r"^\| (.+?) \| ([0-9, ]+) \|$", table, re.MULTILINE)
    return {item.strip(): [n.strip() for n in nums.split(",")] for item, nums in rows}


@pytest.mark.req("P1-G3")
def test_records_are_numbered_from_0001_without_gaps() -> None:
    numbers = [_number(p) for p in RECORDS]
    assert len(numbers) >= 20, "Phase 1 alone produced records 0001 to 0020"
    assert numbers == [f"{n:04d}" for n in range(1, len(numbers) + 1)]


@pytest.mark.req("P1-G3")
@pytest.mark.parametrize("record", RECORDS, ids=_number)
def test_record_is_accepted_and_complete(record: Path) -> None:
    text = record.read_text()
    assert text.startswith(f"# {_number(record)}: ")
    assert "- **Status:** Accepted" in text
    assert "- **Answers:**" in text
    positions = [text.find(s + "\n") for s in SECTIONS]
    assert -1 not in positions, [s for s, p in zip(SECTIONS, positions, strict=True) if p == -1]
    assert positions == sorted(positions), "sections out of order"
    verified = _section(text, "## Verified by")
    assert re.search(r"^- ", verified, re.MULTILINE), "Verified by lists nothing"
    departures = _section(text, "## Departures").strip()
    assert departures, "Departures must say None. or state each departure with its reason"


@pytest.mark.req("P1-G3")
@pytest.mark.parametrize("record", RECORDS, ids=_number)
def test_record_is_verified_by_a_test_marker(record: Path) -> None:
    number = _number(record)
    marker = f'decision("{number}")'
    in_pytest = any(marker in p.read_text() for p in TESTS.rglob("test_*.py"))
    # A C suite names its decisions in `#define DEC` or per case in FL_TEST(fn, req, "nnnn,...").
    host_tags = (
        tag
        for p in HOST_SUITES
        for tag in re.findall(
            r'^#define DEC "([0-9,]+)"|FL_TEST\(\w+, \S+, "([0-9,]+)"\)',
            p.read_text(),
            re.MULTILINE,
        )
        for tag in tag
        if tag
    )
    in_host = any(number in tag.split(",") for tag in host_tags)
    assert in_pytest or in_host


@pytest.mark.req("P1-G3")
@pytest.mark.parametrize("record", RECORDS, ids=_number)
def test_verified_by_names_existing_tests(record: Path) -> None:
    verified = _section(record.read_text(), "## Verified by")
    for path, name in re.findall(r"`(commandpost/tests/[\w/]+\.py)::(\w+)", verified):
        test_file = REPO / path
        assert test_file.exists(), path
        assert re.search(rf"def {name}\(", test_file.read_text()), f"{path}::{name}"
    suites = {p.name: p for p in HOST_SUITES}
    for file, name in re.findall(r"`(?:[\w/]+/)?(p\d_\w+\.c)::(\w+)`", verified):
        assert file in suites, file
        assert re.search(rf"static void {name}\(", suites[file].read_text()), f"{file}::{name}"


@pytest.mark.req("P1-G3")
def test_every_proposal_open_decision_maps_to_an_accepted_record() -> None:
    mapping = _proposal_map()
    numbers = {_number(p) for p in RECORDS}
    for item in PROPOSAL_OPEN_DECISIONS:
        matches = [k for k in mapping if item.lower() in k.lower()]
        assert matches, f"no row for {item!r}"
        for key in matches:
            assert mapping[key], item
            assert set(mapping[key]) <= numbers, (item, mapping[key])


TRACE = REPO / "docs/test-reports/phase-1-sos-trace.md"
TRACE_COMPONENTS = [
    "tracker",
    "relay",
    "gateway",
    "ingest",
    "state",
    "MQTT",
    "API",
    "WebSocket",
    "dashboard",
    "EVENT_ACK",
]


def _trace_rows() -> list[list[str]]:
    lines = [ln for ln in TRACE.read_text().splitlines() if re.match(r"^\| *\d+ *\|", ln)]
    return [[c.strip() for c in ln.strip("|").split("|")] for ln in lines]


@pytest.mark.req("P1-G1")
def test_sos_trace_covers_every_hop_in_order() -> None:
    rows = _trace_rows()
    assert [int(r[0]) for r in rows] == list(range(1, len(rows) + 1))
    text = " ".join(" ".join(r) for r in rows)
    positions = [text.find(c) for c in TRACE_COMPONENTS]
    assert -1 not in positions, [
        c for c, p in zip(TRACE_COMPONENTS, positions, strict=True) if p < 0
    ]


@pytest.mark.req("P1-G1")
def test_every_sos_trace_step_cites_a_spec_section_and_evidence() -> None:
    for row in _trace_rows():
        cited = " ".join(row)
        assert "spec.md#" in cited, f"step {row[0]} cites no spec section"
        assert re.search(r"(test-vectors|mqtt/|storage/|api/)", cited), (
            f"step {row[0]} cites no vector"
        )


@pytest.mark.req("P1-G1")
def test_sos_trace_reports_no_gaps() -> None:
    gaps = _section(TRACE.read_text(), "## Gaps").strip()
    assert gaps.startswith("None"), gaps
