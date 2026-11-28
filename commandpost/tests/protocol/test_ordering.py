"""Ordering of delayed position samples (plan.md Phase 1, Security and ordering, milestone 7)."""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.protocol.ordering import (
    PositionOutcome,
    Sample,
    TrackerModel,
    classify_position,
    comms_loss_threshold_ms,
)

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R12"),
    pytest.mark.decision("0012"),
    pytest.mark.decision("0015"),
]

ORDERING: dict[str, Any] = json.loads(
    (Path(__file__).resolve().parents[3] / "protocol/test-vectors/ordering.json").read_text()
)


def _flags(names: list[str]) -> StatusFlag:
    flags = StatusFlag(0)
    for name in names:
        flags |= StatusFlag[name]
    return flags


@pytest.mark.parametrize("scenario", ORDERING["scenarios"], ids=lambda s: s["name"])
def test_ordering_vector(scenario: dict[str, Any]) -> None:
    model = TrackerModel()
    for step in scenario["steps"]:
        m = step["message"]
        sample = Sample(
            MsgType[m["type"]],
            m["key_ver"],
            m["counter"],
            m["received_at_ms"],
            _flags(m["flags"]),
            m["fix_time"],
            m["lat_e7"],
            m["lon_e7"],
            m["battery_mv"],
        )
        r = model.apply(sample)
        e = step["expected"]
        assert str(r.position) == e["position"]
        assert r.marker_moved == e["marker_moved"]
        assert r.trail_point_added == e["trail_point_added"]
        assert r.geofences_evaluated == e["geofences_evaluated"]
        assert r.last_seen_refreshed == e["last_seen_refreshed"]
        assert r.fields_applied == e["fields_applied"]
        assert list(r.alerts_cleared) == e["alerts_cleared"]
    final = scenario["final"]
    assert sorted(model.trail) == final["trail_fix_times"]
    assert sorted(model.active_alerts) == final["active_alerts"]
    assert model.battery_mv == final["battery_mv"]


def test_vectors_cover_every_case_in_the_plan_table() -> None:
    names = {s["name"] for s in ORDERING["scenarios"]}
    assert {"late_relayed_status", "sos_with_older_fix", "equal_sample_times", "no_fix_update"} <= (
        names
    )
    outcomes = {s["expected"]["position"] for sc in ORDERING["scenarios"] for s in sc["steps"]}
    assert outcomes == {o.value for o in PositionOutcome}


def test_classify_matches_the_s6_table() -> None:
    assert classify_position(1000, 0) is PositionOutcome.NO_FIX
    assert classify_position(None, 1000) is PositionOutcome.NEW_LATEST
    assert classify_position(1000, 1001) is PositionOutcome.NEW_LATEST
    assert classify_position(1000, 1000) is PositionOutcome.SAME_SAMPLE
    assert classify_position(1000, 999) is PositionOutcome.LATE_SAMPLE


def test_comms_loss_thresholds_match_the_snapshot_config() -> None:
    assert comms_loss_threshold_ms(moving=True) == 35_000
    assert comms_loss_threshold_ms(moving=False) == 200_000
