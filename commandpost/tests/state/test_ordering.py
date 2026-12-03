"""The Phase 1 ordering table run through the state service (plan Phase 6, milestone 2).

Every scenario of `protocol/test-vectors/ordering.json` is fed, message by message, into the state
service as schema-valid bus messages. After each message the stored marker, trail, geofence
evaluation, last-seen, battery, flags, and alert clearing must match the vector's expectation,
and the final state must match the scenario's final state.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.storage import transaction
from tests.state.harness import StateRig, rectangle, uplink

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

VECTORS = Path(__file__).resolve().parents[3] / "protocol" / "test-vectors" / "ordering.json"
SCENARIOS: list[dict[str, Any]] = json.loads(VECTORS.read_text())["scenarios"]
BASE_MS = 1_794_787_200_000
DEV = 1


def _flags(names: list[str]) -> StatusFlag:
    flags = StatusFlag(0)
    for name in names:
        flags |= StatusFlag[name]
    return flags


def _payload(m: dict[str, Any]) -> dict[str, Any]:
    kind = MsgType[m["type"]]
    flags = int(_flags(m["flags"]))
    position = {"fix_time": m["fix_time"], "lat_e7": m["lat_e7"], "lon_e7": m["lon_e7"]}
    if kind is MsgType.STATUS:
        fix = m["fix_time"] != 0
        body = {
            **position,
            "speed_cms": 0,
            "hdop_x10": 9 if fix else 0xFF,
            "sats": 10 if fix else 0,
            "battery_mv": m["battery_mv"],
            "flags": flags,
        }
    else:
        # The vectors leave event IDs out; every urgent message here is its own event.
        body = {**position, "event_id": m["counter"], "attempt": 1, "flags": flags}
    return uplink(
        kind, DEV, m["counter"], BASE_MS + m["received_at_ms"], body, key_ver=m["key_ver"]
    )


def _active(srig: StateRig) -> list[str]:
    return sorted(
        r["kind"]
        for r in srig.db.execute(
            "SELECT kind FROM alerts WHERE dev_id = ? AND cleared_at_ms IS NULL", (DEV,)
        )
    )


def _cleared_at(srig: StateRig, at: int) -> list[str]:
    return sorted(
        r["kind"]
        for r in srig.db.execute(
            "SELECT kind FROM alerts WHERE dev_id = ? AND cleared_at_ms = ?", (DEV, at)
        )
    )


def test_vectors_include_the_cases_the_plan_names() -> None:
    names = {s["name"] for s in SCENARIOS}
    assert {"late_relayed_status", "sos_with_older_fix"} <= names


@pytest.mark.req("P6-R02")
@pytest.mark.decision("0012")
@pytest.mark.decision("0015")
@pytest.mark.parametrize("scenario", SCENARIOS, ids=[s["name"] for s in SCENARIOS])
def test_state_service_passes_the_ordering_table(srig: StateRig, scenario: dict[str, Any]) -> None:
    srig.clock.now = BASE_MS - 1_000
    # One fence around every sample, so its membership row shows whether it was evaluated.
    fence = srig.fence(rectangle(-74.001, 40.499, -73.999, 40.501))
    for step, item in enumerate(scenario["steps"]):
        m, expected = item["message"], item["expected"]
        where = f"{scenario['name']} step {step}"
        srig.clock.now = BASE_MS + m["received_at_ms"]
        if (
            srig.db.execute("SELECT key_ver FROM devices WHERE dev_id = ?", (DEV,)).fetchone()[0]
            != m["key_ver"]
        ):
            with transaction(srig.ingest_db):  # re-provisioned (ingest syncs the keystore)
                srig.ingest_db.execute(
                    "UPDATE devices SET key_ver = ? WHERE dev_id = ?", (m["key_ver"], DEV)
                )
        before = srig.db.execute("SELECT * FROM trackers WHERE dev_id = ?", (DEV,)).fetchone()
        trail_before = srig.trail(DEV)
        member_before = srig.membership(fence, DEV)

        srig.publish(_payload(m))

        row = srig.tracker(DEV)
        sample = (m["fix_time"], m["lat_e7"], m["lon_e7"])
        marker = (row["fix_time"], row["lat_e7"], row["lon_e7"])
        if expected["marker_moved"]:
            assert marker == sample, where
        else:
            old = (before["fix_time"], before["lat_e7"], before["lon_e7"]) if before else None
            assert marker == (old or (None, None, None)), where
        if expected["trail_point_added"]:
            assert sorted({*trail_before, sample}) == srig.trail(DEV), where
            assert len(srig.trail(DEV)) == len(trail_before) + 1, where
        else:
            assert srig.trail(DEV) == trail_before, where
        member = srig.membership(fence, DEV)
        if expected["geofences_evaluated"]:
            assert member is not None, where
            assert member["fix_time"] == m["fix_time"], where
            assert member["inside"] == 1, where
        else:
            assert (dict(member) if member else None) == (
                dict(member_before) if member_before else None
            ), where
        assert expected["last_seen_refreshed"] is True
        assert row["last_seen_at_ms"] == srig.clock(), where
        applied = (row["flags"], row["moving"], row["last_counter"], row["key_ver"])
        if expected["fields_applied"]:
            flags = _flags(m["flags"])
            assert applied == (
                int(flags),
                int(bool(flags & StatusFlag.MOVING)),
                m["counter"],
                m["key_ver"],
            ), where
            if m["type"] == "STATUS":
                assert row["battery_mv"] == m["battery_mv"], where
        else:
            assert before is not None
            assert applied == (
                before["flags"],
                before["moving"],
                before["last_counter"],
                before["key_ver"],
            ), where
            assert row["battery_mv"] == before["battery_mv"], where
        assert _cleared_at(srig, srig.clock()) == sorted(expected["alerts_cleared"]), where

    final = scenario["final"]
    row = srig.tracker(DEV)
    assert (row["fix_time"], row["lat_e7"], row["lon_e7"]) == (
        final["marker"]["fix_time"],
        final["marker"]["lat_e7"],
        final["marker"]["lon_e7"],
    )
    assert [p[0] for p in srig.trail(DEV)] == final["trail_fix_times"]
    assert row["last_seen_at_ms"] == BASE_MS + final["last_seen_at_ms"]
    assert row["battery_mv"] == final["battery_mv"]
    assert row["flags"] == int(_flags(final["flags"]))
    assert _active(srig) == sorted(final["active_alerts"])
