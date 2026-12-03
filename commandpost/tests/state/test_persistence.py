"""State is persisted and restored after a restart (plan Phase 6, milestone 8).

The state service keeps nothing in memory between messages: every rule reads SQLite. A restart
is a new `State` on a new connection to the same database, with new bus subscriptions.
"""

import json
import os
import select
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import MsgType, StatusFlag
from fireteam_link.protocol.ordering import comms_loss_threshold_ms
from fireteam_link.storage import migrate
from tests.state.harness import StateRig, rectangle, state_tables, uplink, urgent_body

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

KILLED_WRITER = Path(__file__).with_name("killed_writer.py")
T0 = 1_794_787_100
CONVEX = rectangle(-74.0010, 40.4990, -73.9990, 40.5010)


def _fix(i: int, lat: int, lon: int) -> Fix:
    return Fix(T0 + i, lat, lon, 120, 9, 10)


def _steps(srig: StateRig) -> list[Callable[[], object]]:
    """A short mission that leaves every kind of state behind: trails, battery and motion,
    fence membership, an active SOS, a cleared man-down, an active and a cleared comms loss."""
    s = srig

    def tick_after(ms: int) -> Callable[[], None]:
        def run() -> None:
            s.clock.advance(ms)
            s.state.tick()

        return run

    return [
        lambda: s.fence(CONVEX),
        lambda: s.status(1, _fix(0, 405_000_000, -740_000_000), moving=True, battery_mv=3950),
        lambda: s.status(2, _fix(0, 404_900_000, -740_100_000), moving=False, battery_mv=3800),
        lambda: s.status(3, _fix(0, 405_000_500, -740_000_000), moving=True),
        tick_after(10_000),
        lambda: s.status(1, _fix(10, 404_900_000, -740_000_000), moving=True, battery_mv=3940),
        lambda: s.urgent(2, MsgType.MAN_DOWN, 9, _fix(0, 404_900_000, -740_100_000)),
        lambda: s.status(3, _fix(10, 405_000_600, -740_000_000), moving=True),
        tick_after(2_000),
        lambda: s.urgent(2, MsgType.MAN_DOWN, 9, _fix(0, 404_900_000, -740_100_000), attempt=2),
        lambda: s.status(2, _fix(12, 404_900_000, -740_100_000), moving=False),
        lambda: s.urgent(3, MsgType.SOS, 4, _fix(10, 405_000_600, -740_000_000)),
        tick_after(35_000),
        lambda: s.status(1, _fix(47, 405_000_000, -740_000_000), moving=True),
        tick_after(8_000),
        lambda: s.urgent(3, MsgType.SOS, 4, _fix(10, 405_000_600, -740_000_000), attempt=2),
        lambda: s.status(1, None, moving=True, battery_mv=3930),
        tick_after(40_000),
        lambda: s.status(2, _fix(97, 404_900_000, -739_999_000), moving=True),
        tick_after(1_000),
    ]


def _api_snapshot(srig: StateRig) -> dict[str, Any]:
    snapshot = srig.api.snapshot({"state": True})
    return snapshot


@pytest.mark.req("P6-R08")
@pytest.mark.decision("0013")
@pytest.mark.decision("0015")
def test_snapshot_before_a_restart_equals_the_snapshot_after(srig: StateRig) -> None:
    for step in _steps(srig):
        step()
    kinds = {(a["kind"], a["cleared_at_ms"] is None) for a in srig.alerts()}
    assert {
        ("sos", True),
        ("man_down", False),
        ("comms_loss", True),
        ("comms_loss", False),
    } <= kinds
    assert {("geofence_exit", False), ("geofence_enter", False)} <= kinds

    tables, api = state_tables(srig.db), _api_snapshot(srig)
    srig.restart()
    assert state_tables(srig.db) == tables
    assert _api_snapshot(srig) == api


def _run(db_path: Path, restart_after: int | None) -> dict[str, list[tuple[Any, ...]]]:
    migrate(db_path)
    srig = StateRig(db_path)
    try:
        for i, step in enumerate(_steps(srig)):
            step()
            if i == restart_after:
                srig.restart()
        # After the run: a retry of the active SOS, fresh traffic, and silence.
        srig.clock.advance(4_000)
        srig.urgent(3, MsgType.SOS, 4, _fix(10, 405_000_600, -740_000_000), attempt=3)
        srig.status(1, _fix(150, 405_000_000, -740_000_000), moving=True)
        srig.clock.advance(35_000)
        srig.state.tick()
        assert len(srig.ack_requests) == 5
        return state_tables(srig.db)
    finally:
        srig.close()


@pytest.mark.req("P6-R08")
@pytest.mark.decision("0013")
@pytest.mark.parametrize("restart_after", [0, 4, 9, 12, 16, 19])
def test_restored_state_drives_the_same_decisions_as_an_uninterrupted_run(
    tmp_path: Path, restart_after: int
) -> None:
    """A restart at any point changes nothing that follows: retries stay retries, an active comms
    loss is still cleared by fresh traffic, and membership still gates fence alerts."""
    reference = _run(tmp_path / "reference.db", None)
    assert _run(tmp_path / "restarted.db", restart_after) == reference


def _locked(db_path: Path) -> bool:
    probe = sqlite3.connect(db_path, timeout=0, autocommit=True)
    try:
        probe.execute("BEGIN IMMEDIATE")
        probe.execute("ROLLBACK")
    except sqlite3.OperationalError as exc:
        if "locked" not in str(exc):
            raise
        return True
    finally:
        probe.close()
    return False


def _kill_inside_transaction(srig: StateRig, args: list[str]) -> None:
    child = subprocess.Popen(
        [sys.executable, str(KILLED_WRITER), str(srig.db_path), str(srig.clock()), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        assert child.stdout is not None
        ready, _, _ = select.select([child.stdout], [], [], 20)
        assert ready, "the child never reached its transaction"
        line = child.stdout.readline().strip()
        assert line == "in-transaction", (line, child.stderr.read() if child.stderr else "")
        assert _locked(srig.db_path), "the child holds the write lock of an open transaction"
        os.kill(child.pid, signal.SIGKILL)
        assert child.wait(timeout=10) == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()
        for stream in (child.stdout, child.stderr):
            if stream:
                stream.close()


@pytest.mark.req("P6-R08")
@pytest.mark.decision("0015")
@pytest.mark.parametrize("operation", ["urgent uplink", "comms-loss tick"])
def test_a_process_killed_mid_transaction_restores_the_last_committed_state(
    srig: StateRig, operation: str
) -> None:
    fence = srig.fence(CONVEX)
    srig.status(1, _fix(0, 405_000_000, -740_000_000), moving=True)
    srig.clock.advance(35_000 if operation == "comms-loss tick" else 3_000)
    payload = uplink(
        MsgType.SOS,
        1,
        2,
        srig.clock(),
        urgent_body(6, _fix(3, 404_900_000, -740_000_000), StatusFlag.SOS_ACTIVE),
    )
    srig.commit_packet(payload)  # ingest committed and published it before the crash
    committed = state_tables(srig.db)
    api = _api_snapshot(srig)

    if operation == "urgent uplink":
        args = ["uplink", "fl/v1/up/urgent/1", json.dumps(payload)]
    else:
        args = ["tick"]
    _kill_inside_transaction(srig, args)

    srig.restart()
    assert srig.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    assert not _locked(srig.db_path)
    assert state_tables(srig.db) == committed
    assert _api_snapshot(srig) == api

    # The broker redelivers what the killed process never acknowledged; ticks continue.
    if operation == "urgent uplink":
        srig.redeliver(payload)
        assert [(a["kind"], a["event_id"]) for a in srig.alerts()] == [
            ("geofence_exit", None),
            ("sos", 6),
        ]
        assert len(srig.ack_requests) == 1
    else:
        srig.state.tick()
        assert [a["kind"] for a in srig.alerts()] == ["comms_loss"]
        assert srig.clock() - srig.tracker(1)["last_seen_at_ms"] == comms_loss_threshold_ms(True)
    assert srig.membership(fence, 1) is not None
