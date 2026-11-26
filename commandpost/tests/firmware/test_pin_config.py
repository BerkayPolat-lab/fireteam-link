"""The pin headers, decision 0021, and the wiring document agree (P2-R09, P2-G5)."""

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
DECISION = REPO / "docs/decisions/0021-pin-assignments.md"
WIRING = REPO / "docs/hardware/tracker-wiring.md"
HEADERS = {
    "tracker": REPO / "firmware/tracker/main/pin_config.h",
    "gateway": REPO / "firmware/gateway/main/pin_config.h",
}
SECTIONS = {"tracker": "### Tracker V2 pins", "gateway": "### Gateway pins"}
ROW = re.compile(r"^\|\s*`(FL_PIN_\w+)`\s*\|\s*(\d+)\s*\|", re.MULTILINE)


def header_pins(path: Path) -> dict[str, int]:
    pins: dict[str, int] = {}
    for name, value in re.findall(r"^#define\s+(FL_PIN_\w+)\s+(\d+)\b", path.read_text(), re.M):
        assert name not in pins, f"{path.name} defines {name} twice"
        pins[name] = int(value)
    return pins


def section(text: str, heading: str) -> str:
    start = text.index(heading) + len(heading)
    end = text.find("\n### ", start)
    return text[start : end if end >= 0 else None]


def table_pins(text: str) -> dict[str, int]:
    pins: dict[str, int] = {}
    for name, gpio in ROW.findall(text):
        assert name not in pins, f"{name} appears twice in one table"
        pins[name] = int(gpio)
    return pins


def reserved_gpios(text: str) -> set[int]:
    table = section(text, "### Pins nobody may use")
    gpios: set[int] = set()
    for cell in re.findall(r"^\|\s*([\d ,to]+?)\s*\|", table, re.M):
        for part in cell.split(","):
            bounds = [int(n) for n in re.findall(r"\d+", part)]
            gpios.update(range(bounds[0], bounds[-1] + 1))
    return gpios


@pytest.mark.phase2
@pytest.mark.req("P2-R09")
@pytest.mark.req("P2-G5")
@pytest.mark.decision("0021")
@pytest.mark.parametrize("board", sorted(HEADERS))
def test_decision_table_matches_header(board: str) -> None:
    documented = table_pins(section(DECISION.read_text(), SECTIONS[board]))
    assert documented, f"no pin rows under {SECTIONS[board]!r}"
    assert documented == header_pins(HEADERS[board])


@pytest.mark.phase2
@pytest.mark.req("P2-R09")
@pytest.mark.req("P2-G5")
@pytest.mark.decision("0021")
def test_wiring_document_matches_tracker_header() -> None:
    assert table_pins(WIRING.read_text()) == header_pins(HEADERS["tracker"])


@pytest.mark.phase2
@pytest.mark.req("P2-R09")
@pytest.mark.decision("0021")
@pytest.mark.parametrize("board", sorted(HEADERS))
def test_no_pin_is_assigned_twice(board: str) -> None:
    pins = header_pins(HEADERS[board])
    gpios = list(pins.values())
    # The gateway's two front-end pins are alternatives for different board revisions.
    assert len(gpios) == len(set(gpios)), pins


@pytest.mark.phase2
@pytest.mark.req("P2-R09")
@pytest.mark.decision("0021")
@pytest.mark.parametrize("board", sorted(HEADERS))
def test_no_reserved_pin_is_used(board: str) -> None:
    reserved = reserved_gpios(DECISION.read_text())
    assert {18, 19, 20, 43, 44} <= reserved
    used = {name: gpio for name, gpio in header_pins(HEADERS[board]).items() if gpio in reserved}
    assert not used, f"{board} uses reserved pins: {used}"
