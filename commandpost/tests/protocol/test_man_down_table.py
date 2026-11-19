"""The D5 state transition table (plan.md Phase 1, Radio and firmware, milestone 5).

Parses spec section 9.3 and checks that every row is reachable from the initial state of its
machine and that every state has an exit. Phase 3 turns each row into a firmware test case.
"""

import re
from collections import defaultdict
from pathlib import Path

import pytest

pytestmark = [pytest.mark.phase1, pytest.mark.req("P1-R05"), pytest.mark.decision("0006")]

SPEC = Path(__file__).resolve().parents[3] / "protocol/spec.md"
INITIAL = {"SOS": "SOS_IDLE", "Man-down": "MONITORING"}
PLAN_STATES = {
    "SOS": {"SOS_IDLE", "SOS_ACTIVE"},
    "Man-down": {
        "MONITORING",
        "IMPACT_SEEN",
        "STILLNESS_CHECK",
        "COUNTDOWN",
        "ALARM_ACTIVE",
        "COOL_DOWN",
    },
}


def _rows() -> list[dict[str, str]]:
    text = SPEC.read_text()
    section = text[text.index("### 9.3 State transition table") : text.index("### 9.4")]
    lines = [line for line in section.splitlines() if line.startswith("|")]
    header = [c.strip() for c in lines[0].strip("|").split("|")]
    rows = []
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip("|").split("|")]
        row = dict(zip(header, cells, strict=True))
        for key in ("From", "To"):
            row[key] = row[key].strip("`")
        rows.append(row)
    return rows


ROWS = _rows()


def test_table_covers_both_machines_and_every_plan_state() -> None:
    for machine, states in PLAN_STATES.items():
        seen = {r["From"] for r in ROWS if r["Machine"] == machine}
        seen |= {r["To"] for r in ROWS if r["Machine"] == machine}
        assert seen == states, machine
    assert len({r["Row"] for r in ROWS}) == len(ROWS)


@pytest.mark.parametrize("machine", sorted(PLAN_STATES))
def test_every_row_is_reachable(machine: str) -> None:
    edges: dict[str, set[str]] = defaultdict(set)
    for r in ROWS:
        if r["Machine"] == machine:
            edges[r["From"]].add(r["To"])
    reached = {INITIAL[machine]}
    frontier = [INITIAL[machine]]
    while frontier:
        for nxt in edges[frontier.pop()]:
            if nxt not in reached:
                reached.add(nxt)
                frontier.append(nxt)
    unreachable = [r["Row"] for r in ROWS if r["Machine"] == machine and r["From"] not in reached]
    assert unreachable == []


@pytest.mark.parametrize("machine", sorted(PLAN_STATES))
def test_every_state_has_an_exit(machine: str) -> None:
    for state in PLAN_STATES[machine]:
        exits = [
            r["Row"]
            for r in ROWS
            if r["Machine"] == machine and r["From"] == state and r["To"] != state
        ]
        assert exits, f"{state} has no exit"


def test_plan_behaviors_are_rows() -> None:
    def has(machine: str, src: str, event: str, dst: str) -> bool:
        return any(
            r["Machine"] == machine
            and r["From"] == src
            and r["To"] == dst
            and re.search(event, r["Event"], re.IGNORECASE)
            for r in ROWS
        )

    assert has("SOS", "SOS_IDLE", r"SOS button held 1,500 ms", "SOS_ACTIVE")
    assert has("SOS", "SOS_ACTIVE", r"User button held 3,000 ms", "SOS_IDLE")  # wearer clears
    assert has("Man-down", "COUNTDOWN", r"short press", "MONITORING")  # cancel
    assert has("Man-down", "COUNTDOWN", r"SOS button held", "MONITORING")  # SOS ends countdown
    assert has("Man-down", "COUNTDOWN", r"15,000 ms expired", "ALARM_ACTIVE")
    assert has("Man-down", "ALARM_ACTIVE", r"Movement", "ALARM_ACTIVE")  # latched
    assert has("Man-down", "ALARM_ACTIVE", r"User button held 3,000 ms", "COOL_DOWN")  # rearm
    assert has("Man-down", "COOL_DOWN", r"10,000 ms expired", "MONITORING")
