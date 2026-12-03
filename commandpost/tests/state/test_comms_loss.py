"""Communications loss: three missed intervals at the last reported cadence, with jitter
(plan Phase 6, milestone 5; decision 0005 and spec section 8).

The threshold is `3 x interval x 1.1 + 2,000 ms` for the cadence implied by the last applied
`MOVING` flag: 35,000 ms moving and 200,000 ms still. The state service's `tick` raises the
alert once the time since last-seen reaches the threshold; fresh traffic clears it.
"""

import time
from pathlib import Path

import pytest

from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import (
    COMMS_LOSS_INTERVALS,
    COMMS_LOSS_JITTER_PCT,
    COMMS_LOSS_MARGIN_MS,
    STATUS_MOVING_MS,
    STATUS_STILL_MS,
    MsgType,
)
from fireteam_link.protocol.ordering import comms_loss_threshold_ms
from fireteam_link.state.core import State, monotonic_ms
from fireteam_link.storage import now_ms
from tests.state.harness import Clock, StateRig

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

FIX = Fix(1_794_787_195, 405_000_000, -740_000_000)
CADENCES = [(True, STATUS_MOVING_MS, 35_000), (False, STATUS_STILL_MS, 200_000)]
IDS = ["10 s moving", "60 s still"]


def _lost(srig: StateRig, dev: int = 1) -> bool:
    return bool(srig.tracker(dev)["comms_lost"])


def _alerts(srig: StateRig) -> list[tuple[int, int, int | None]]:
    return [(a["dev_id"], a["raised_at_ms"], a["cleared_at_ms"]) for a in srig.alerts("comms_loss")]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
@pytest.mark.parametrize(("moving", "interval", "threshold"), CADENCES, ids=IDS)
def test_threshold_is_three_jittered_intervals_plus_margin(
    moving: bool, interval: int, threshold: int
) -> None:
    computed = COMMS_LOSS_INTERVALS * interval * COMMS_LOSS_JITTER_PCT // 100
    assert computed + COMMS_LOSS_MARGIN_MS == threshold == comms_loss_threshold_ms(moving)


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
@pytest.mark.decision("0012")
@pytest.mark.parametrize(("moving", "interval", "threshold"), CADENCES, ids=IDS)
def test_not_raised_just_inside_and_raised_just_outside_the_threshold(
    srig: StateRig, moving: bool, interval: int, threshold: int
) -> None:
    srig.status(1, FIX, moving=moving)
    last_seen = srig.clock()
    srig.clock.advance(threshold - 1)
    srig.state.tick()
    assert not _lost(srig)
    assert _alerts(srig) == []
    srig.clock.advance(1)
    srig.state.tick()
    assert _lost(srig)
    assert _alerts(srig) == [(1, last_seen + threshold, None)]
    alert = srig.alerts("comms_loss")[0]
    assert (alert["fix_time"], alert["lat_e7"], alert["lon_e7"]) == (
        FIX.fix_time,
        FIX.lat_e7,
        FIX.lon_e7,
    )
    srig.clock.advance(interval)
    srig.state.tick()
    assert len(_alerts(srig)) == 1, "raised once, not on every tick"
    assert srig.changes("alert")[0]["kind"] == "comms_loss"
    assert srig.changes("tracker")[-1]["comms_lost"] is True


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
@pytest.mark.parametrize(("moving", "interval", "threshold"), CADENCES, ids=IDS)
def test_jittered_traffic_and_two_missed_intervals_do_not_raise(
    srig: StateRig, moving: bool, interval: int, threshold: int
) -> None:
    """Statuses at the slowest jitter (+10%) never raise the alert, nor do two missed ones;
    the third missed interval does."""
    slow = interval * 110 // 100
    for _ in range(20):
        srig.status(1, FIX, moving=moving)
        for _second in range(slow // 1000):
            srig.clock.advance(1000)
            srig.state.tick()
    assert _alerts(srig) == []
    srig.status(1, FIX, moving=moving)
    last_seen = srig.clock()
    for _second in range(3 * slow // 1000):  # two sends missed, the third is late
        srig.clock.advance(1000)
        srig.state.tick()
    assert 3 * slow < threshold
    assert _alerts(srig) == []
    while not _lost(srig):
        srig.clock.advance(1000)
        srig.state.tick()
    assert _alerts(srig) == [(1, last_seen + threshold, None)]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
def test_moving_to_still_switches_to_the_60_s_threshold(srig: StateRig) -> None:
    srig.status(1, FIX, moving=True)
    srig.clock.advance(5_000)
    srig.status(1, FIX, moving=False)  # stopped
    last_seen = srig.clock()
    srig.clock.advance(comms_loss_threshold_ms(True) + 1)
    srig.state.tick()
    assert not _lost(srig), "a still tracker sends every 60 s"
    srig.clock.now = last_seen + comms_loss_threshold_ms(False) - 1
    srig.state.tick()
    assert not _lost(srig)
    srig.clock.advance(1)
    srig.state.tick()
    assert _alerts(srig) == [(1, last_seen + 200_000, None)]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
def test_still_to_moving_switches_to_the_10_s_threshold(srig: StateRig) -> None:
    srig.status(1, FIX, moving=False)
    srig.clock.advance(20_000)
    srig.status(1, FIX, moving=True)  # started moving: sent at once (spec 8)
    last_seen = srig.clock()
    srig.clock.advance(comms_loss_threshold_ms(True) - 1)
    srig.state.tick()
    assert not _lost(srig)
    srig.clock.advance(1)
    srig.state.tick()
    assert _alerts(srig) == [(1, last_seen + 35_000, None)]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
@pytest.mark.decision("0015")
def test_late_status_does_not_change_the_cadence(srig: StateRig) -> None:
    """The cadence is the last *reported* one: a late relayed still status sent before the newest
    moving status refreshes last-seen but keeps the 10 s threshold."""
    srig.status(1, FIX, moving=True, counter=10)
    srig.clock.advance(1_000)
    srig.status(1, FIX, moving=False, counter=9, hop_count=1)
    last_seen = srig.clock()
    assert srig.tracker(1)["moving"] == 1
    srig.clock.advance(35_000)
    srig.state.tick()
    assert _alerts(srig) == [(1, last_seen + 35_000, None)]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
@pytest.mark.decision("0015")
@pytest.mark.parametrize("kind", [MsgType.STATUS, MsgType.SOS])
def test_fresh_traffic_clears_the_alert_once(srig: StateRig, kind: MsgType) -> None:
    srig.status(1, FIX, moving=True)
    srig.clock.advance(35_000)
    srig.state.tick()
    raised = srig.clock()
    srig.clock.advance(12_000)
    if kind is MsgType.STATUS:
        srig.status(1, FIX, moving=True)
    else:
        srig.urgent(1, MsgType.SOS, 1, FIX)
    cleared = srig.clock()
    assert _alerts(srig) == [(1, raised, cleared)]
    assert not _lost(srig)
    clears = [c for c in srig.changes("alert") if c["kind"] == "comms_loss"]
    assert [c["cleared_at_ms"] for c in clears] == [None, cleared]

    for _ in range(3):  # more fresh traffic and ticks change nothing
        srig.clock.advance(10_000)
        srig.status(1, FIX, moving=True)
        srig.state.tick()
    assert _alerts(srig) == [(1, raised, cleared)]
    assert [c for c in srig.changes("alert") if c["kind"] == "comms_loss"] == clears

    srig.clock.advance(35_000)  # a new silence is a new alert
    srig.state.tick()
    assert len(_alerts(srig)) == 2


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0012")
def test_a_message_received_before_the_loss_does_not_clear_it(srig: StateRig) -> None:
    """A message ingest received long ago (queued while the state service was down) is not fresh
    traffic: it refreshes nothing past its receive time and leaves the alert raised."""
    srig.status(1, FIX, moving=True, counter=1)
    old = srig.clock()
    srig.clock.advance(35_000)
    srig.state.tick()
    payload = srig.status(1, FIX, moving=True, counter=2)
    srig.clock.advance(10_000)
    assert payload["received_at_ms"] == old + 35_000
    queued = {**payload, "counter": 3, "msg_key": "1:3:3", "received_at_ms": old + 1}
    srig.publish(queued)
    assert _alerts(srig)[0][2] == old + 35_000, "cleared by counter 2, not by the queued copy"
    srig.clock.advance(35_000)
    srig.state.tick()
    srig.clock.advance(5_000)
    late = {**payload, "counter": 4, "msg_key": "1:3:4", "received_at_ms": srig.clock() - 41_000}
    srig.publish(late)
    assert _lost(srig), "a message older than the threshold is not fresh traffic"
    assert _alerts(srig)[1][2] is None


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0005")
def test_each_tracker_has_its_own_timer(srig: StateRig) -> None:
    start = srig.clock()
    srig.status(1, FIX, moving=True)
    srig.status(2, FIX, moving=False)
    srig.clock.advance(35_000)
    srig.status(3, FIX, moving=True)
    srig.state.tick()
    assert [a[:2] for a in _alerts(srig)] == [(1, start + 35_000)]
    srig.clock.advance(165_000)
    srig.state.tick()
    assert sorted(a[:2] for a in _alerts(srig)) == [
        (1, start + 35_000),
        (2, start + 200_000),
        (3, start + 200_000),
    ]


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0017")
@pytest.mark.parametrize("step_ms", [60_000, -600_000], ids=["forward", "backward"])
def test_a_wall_clock_step_neither_raises_nor_delays_the_alert(db_path: Path, step_ms: int) -> None:
    """Interval timers such as communications loss use the monotonic clock (decision 0017):
    the RTC or network time stepping the wall clock changes nothing."""
    monotonic = Clock(0)
    srig = StateRig(db_path, monotonic=monotonic)
    try:
        srig.status(1, FIX, moving=True)
        srig.clock.advance(step_ms + 1_000)
        monotonic.advance(1_000)
        srig.state.tick()
        assert _alerts(srig) == [], "a forward step is not silence"
        srig.clock.advance(33_999)
        monotonic.advance(33_999)
        srig.state.tick()
        assert _alerts(srig) == []
        srig.clock.advance(1)
        monotonic.advance(1)
        srig.state.tick()
        assert _alerts(srig) == [(1, srig.clock(), None)], "a backward step does not delay it"
        srig.clock.advance(5_000)
        monotonic.advance(5_000)
        srig.status(1, FIX, moving=True)
        assert _alerts(srig)[0][2] == srig.clock()
    finally:
        srig.close()


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0017")
def test_after_a_restart_the_stored_last_seen_times_the_silence(db_path: Path) -> None:
    """A restarted service has no monotonic reading for a tracker until it hears it again, so
    the stored last-seen stands in, and the alert is still raised on time."""
    monotonic = Clock(0)
    srig = StateRig(db_path, monotonic=monotonic)
    try:
        srig.status(1, FIX, moving=True)
        last_seen = srig.clock()
        srig.restart()
        srig.clock.advance(34_999)
        monotonic.advance(34_999)
        srig.state.tick()
        assert _alerts(srig) == []
        srig.clock.advance(1)
        monotonic.advance(1)
        srig.state.tick()
        assert _alerts(srig) == [(1, last_seen + 35_000, None)]
    finally:
        srig.close()


@pytest.mark.req("P6-R05")
@pytest.mark.decision("0017")
def test_the_service_times_silence_with_the_monotonic_clock(srig: StateRig) -> None:
    service = State(srig.db, srig.broker.client("state"))  # as `python -m fireteam_link.state`
    assert service.clock is now_ms
    assert service.monotonic is monotonic_ms
    before = time.monotonic_ns() // 1_000_000
    assert before <= monotonic_ms() <= time.monotonic_ns() // 1_000_000
    assert srig.state.monotonic is srig.clock, "one injected fake clock drives both"
