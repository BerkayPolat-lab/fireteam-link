"""Geofence membership, entry and exit (plan Phase 6, milestones 6 and 7).

The state service evaluates fences only when the marker moves forward (decision 0012), with
Shapely's `covers`: a position on a fence's edge or vertex counts as inside, so a tracker walking
along the boundary does not flicker between entry and exit. Entry and exit alerts are events
whose `cleared_at_ms` equals `raised_at_ms` (decision 0015). Creating or editing a fence
establishes membership without alerts (Pi and browser plan, "Geofence edit").
"""

from collections.abc import Callable

import pytest

from fireteam_link.fake_tracker import Fix
from fireteam_link.protocol.constants import MsgType
from tests.state.harness import StateRig, rectangle

pytestmark = [pytest.mark.phase6, pytest.mark.req("P6-R09")]

T0 = 1_794_787_100
CONVEX = rectangle(-74.0010, 40.4990, -73.9990, 40.5010)
# A U opening north: a bar along the south and two arms, with a notch between the arms.
CONCAVE = [
    (-73.9970, 40.4990),
    (-73.9930, 40.4990),
    (-73.9930, 40.5030),
    (-73.9940, 40.5030),
    (-73.9940, 40.5010),
    (-73.9960, 40.5010),
    (-73.9960, 40.5030),
    (-73.9970, 40.5030),
    (-73.9970, 40.4990),
]
FAR = (404_900_000, -740_100_000)

# (fence, case, lat_e7, lon_e7, inside)
POSITIONS = [
    (CONVEX, "convex centre", 405_000_000, -740_000_000, True),
    (CONVEX, "convex outside", 405_000_000, -739_980_000, False),
    (CONVEX, "convex on an edge", 405_000_000, -739_990_000, True),
    (CONVEX, "convex on a vertex", 404_990_000, -740_010_000, True),
    (CONVEX, "convex 1e-7 inside the edge", 405_000_000, -739_990_001, True),
    (CONVEX, "convex 1e-7 outside the edge", 405_000_000, -739_989_999, False),
    (CONCAVE, "concave in the bar", 405_000_000, -739_950_000, True),
    (CONCAVE, "concave in an arm", 405_020_000, -739_965_000, True),
    (CONCAVE, "concave in the notch", 405_020_000, -739_950_000, False),
    (CONCAVE, "concave on the notch floor", 405_010_000, -739_950_000, True),
    (CONCAVE, "concave on the notch wall", 405_020_000, -739_960_000, True),
    (CONCAVE, "concave on the reflex vertex", 405_010_000, -739_960_000, True),
    (CONCAVE, "concave 1e-7 into the notch", 405_010_001, -739_950_000, False),
    (CONCAVE, "concave outside the hull", 405_040_000, -739_950_000, False),
]


def _kinds(srig: StateRig) -> list[tuple[str, int, int | None]]:
    return [(a["kind"], a["dev_id"], a["geofence_id"]) for a in srig.alerts()]


@pytest.mark.req("P6-R06")
@pytest.mark.decision("0012")
@pytest.mark.decision("0015")
@pytest.mark.parametrize(
    ("ring", "case", "lat", "lon", "inside"), POSITIONS, ids=[p[1] for p in POSITIONS]
)
def test_inside_outside_and_boundary_positions_give_the_decided_result(
    srig: StateRig, ring: list[tuple[float, float]], case: str, lat: int, lon: int, inside: bool
) -> None:
    fence = srig.fence(ring)
    srig.status(1, Fix(T0, *FAR), moving=True)
    assert srig.membership(fence, 1)["inside"] == 0  # type: ignore[index]
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 10, lat, lon), moving=True)
    member = srig.membership(fence, 1)
    assert member is not None
    assert (member["inside"], member["fix_time"], member["geofence_version"]) == (
        int(inside),
        T0 + 10,
        1,
    ), case
    enter = srig.alerts("geofence_enter")
    assert len(enter) == int(inside), case
    if inside:
        a = enter[0]
        assert (a["geofence_id"], a["fix_time"], a["lat_e7"], a["lon_e7"]) == (
            fence,
            T0 + 10,
            lat,
            lon,
        )
        assert a["cleared_at_ms"] == a["raised_at_ms"] == srig.clock()
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 20, *FAR), moving=True)
    exits = srig.alerts("geofence_exit")
    assert len(exits) == int(inside), case
    if inside:
        assert exits[0]["cleared_at_ms"] == exits[0]["raised_at_ms"]
    assert [c["alert_id"] for c in srig.changes("alert")] == [a["alert_id"] for a in srig.alerts()]


@pytest.mark.req("P6-R06")
@pytest.mark.decision("0012")
def test_walking_along_the_boundary_raises_nothing(srig: StateRig) -> None:
    fence = srig.fence(CONCAVE)
    srig.status(1, Fix(T0, 405_000_000, -739_950_000))
    for i, (lat, lon) in enumerate(
        [(405_010_000, -739_950_000), (405_010_000, -739_960_000), (405_030_000, -739_960_000)]
    ):
        srig.clock.advance(10_000)
        srig.status(1, Fix(T0 + 10 * (i + 1), lat, lon))
        assert srig.membership(fence, 1)["inside"] == 1  # type: ignore[index]
    assert srig.alerts() == []


@pytest.mark.req("P6-R06")
@pytest.mark.decision("0012")
def test_a_path_through_the_notch_of_a_concave_fence(srig: StateRig) -> None:
    """Up the west arm, across the notch, and down the east arm: exit and entry, as the polygon
    (not its convex hull) decides."""
    fence = srig.fence(CONCAVE)
    path = [
        (405_020_000, -739_965_000, 1),  # west arm
        (405_020_000, -739_950_000, 0),  # notch
        (405_020_000, -739_935_000, 1),  # east arm
        (405_000_000, -739_935_000, 1),  # bar
        (405_040_000, -739_935_000, 0),  # north of the fence
    ]
    for i, (lat, lon, inside) in enumerate(path):
        srig.clock.advance(10_000)
        srig.status(1, Fix(T0 + 10 * i, lat, lon), moving=True)
        assert srig.membership(fence, 1)["inside"] == inside  # type: ignore[index]
    assert [a["kind"] for a in srig.alerts()] == [
        "geofence_exit",
        "geofence_enter",
        "geofence_exit",
    ]


@pytest.mark.req("P6-R06")
@pytest.mark.decision("0012")
@pytest.mark.parametrize("start_inside", [True, False])
def test_no_fix_late_and_repeated_samples_never_change_membership(
    srig: StateRig, start_inside: bool
) -> None:
    fence = srig.fence(CONVEX)
    first = (405_000_000, -740_000_000) if start_inside else FAR
    other = FAR if start_inside else (405_000_000, -740_000_000)
    srig.status(1, Fix(T0, *first), moving=True)
    before = dict(srig.membership(fence, 1))  # type: ignore[arg-type]
    steps: list[Callable[[], object]] = [
        lambda: srig.status(1, None, moving=True),  # no fix: lat 0, lon 0 would be outside
        lambda: srig.urgent(1, MsgType.SOS, 1, None),  # urgent with no fix
        lambda: srig.status(1, Fix(T0 - 5, *other), moving=True),  # late sample elsewhere
        lambda: srig.urgent(1, MsgType.SOS, 1, Fix(T0 - 3, *other)),  # older fix in an SOS
        lambda: srig.status(1, Fix(T0, *first), moving=True),  # the same sample again
    ]
    for step in steps:
        srig.clock.advance(10_000)
        step()
        assert dict(srig.membership(fence, 1)) == before  # type: ignore[arg-type]
    assert [a["kind"] for a in srig.alerts()] == ["sos"]


@pytest.mark.req("P6-R06")
@pytest.mark.decision("0012")
def test_fences_and_trackers_are_independent(srig: StateRig) -> None:
    convex, concave = srig.fence(CONVEX), srig.fence(CONCAVE, name="Compound")
    srig.status(1, Fix(T0, *FAR))
    srig.status(2, Fix(T0, 405_000_000, -739_950_000))  # in the concave bar
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 10, 405_000_000, -740_000_000))  # into the convex fence
    srig.status(2, Fix(T0 + 10, 405_000_000, -740_000_000))  # from the bar into the convex
    assert _kinds(srig) == [
        ("geofence_enter", 1, convex),
        ("geofence_enter", 2, convex),
        ("geofence_exit", 2, concave),
    ]


@pytest.mark.req("P6-R07")
@pytest.mark.decision("0012")
def test_first_fix_inside_a_fence_raises_nothing(srig: StateRig) -> None:
    fence = srig.fence(CONVEX)
    srig.status(1, None)  # no fix yet: no membership
    assert srig.membership(fence, 1) is None
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0, 405_000_000, -740_000_000))
    assert srig.membership(fence, 1)["inside"] == 1  # type: ignore[index]
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 10, 405_000_100, -740_000_000))
    assert srig.alerts() == []


@pytest.mark.req("P6-R07")
@pytest.mark.decision("0014")
@pytest.mark.parametrize("notified_first", [True, False])
def test_new_fence_drawn_around_a_tracker_raises_nothing(
    srig: StateRig, notified_first: bool
) -> None:
    """The membership comes from the fence notification, or, when a position arrives before the
    state service has seen the notification, from that first evaluation."""
    srig.status(1, Fix(T0, 405_000_000, -740_000_000))
    srig.clock.advance(5_000)
    if notified_first:
        fence = srig.fence(CONVEX)
        member = srig.membership(fence, 1)
        assert member is not None
        assert (member["inside"], member["fix_time"]) == (1, T0)
    else:
        srig.broker._subs = [
            s for s in srig.broker._subs if s[0] != "state" or "notify" not in s[1]
        ]
        fence = srig.fence(CONVEX)
        assert srig.membership(fence, 1) is None
    srig.clock.advance(5_000)
    srig.status(1, Fix(T0 + 10, 405_000_100, -740_000_000))
    assert srig.alerts() == []
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 20, *FAR))
    assert _kinds(srig) == [("geofence_exit", 1, fence)]


@pytest.mark.req("P6-R07")
@pytest.mark.decision("0014")
@pytest.mark.parametrize("notified_first", [True, False])
def test_edited_fence_raises_nothing(srig: StateRig, notified_first: bool) -> None:
    fence = srig.fence(CONVEX)
    srig.status(1, Fix(T0, 405_000_000, -740_000_000))
    srig.clock.advance(5_000)
    moved = rectangle(-73.9985, 40.4990, -73.9965, 40.5010)  # no longer around the tracker
    if not notified_first:
        srig.broker._subs = [
            s for s in srig.broker._subs if s[0] != "state" or "notify" not in s[1]
        ]
    srig.fence(moved, fence)
    if notified_first:
        member = srig.membership(fence, 1)
        assert member is not None
        assert (member["inside"], member["geofence_version"]) == (0, 2)
    srig.clock.advance(5_000)
    srig.status(1, Fix(T0 + 10, 405_000_100, -740_000_000))  # still outside the new shape
    member = srig.membership(fence, 1)
    assert member is not None
    assert (member["inside"], member["geofence_version"]) == (0, 2)
    assert srig.alerts() == []
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 20, 405_000_000, -739_975_000))  # into the new shape
    assert _kinds(srig) == [("geofence_enter", 1, fence)]


@pytest.mark.req("P6-R07")
@pytest.mark.decision("0014")
def test_edit_that_keeps_the_tracker_inside_and_renames_raises_nothing(srig: StateRig) -> None:
    fence = srig.fence(CONVEX)
    srig.status(1, Fix(T0, 405_000_000, -740_000_000))
    srig.fence(rectangle(-74.0020, 40.4980, -73.9980, 40.5020), fence, name="Rally point")
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 10, 405_015_000, -740_000_000))  # inside only the larger shape
    assert srig.alerts() == []


@pytest.mark.req("P6-R07")
@pytest.mark.decision("0014")
def test_deleted_fence_loses_its_membership_and_raises_nothing(srig: StateRig) -> None:
    fence = srig.fence(CONVEX)
    srig.status(1, Fix(T0, 405_000_000, -740_000_000))
    srig.delete_fence(fence)
    assert srig.membership(fence, 1) is None
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 10, *FAR))
    srig.clock.advance(10_000)
    srig.status(1, Fix(T0 + 20, 405_000_000, -740_000_000))
    assert srig.alerts() == []
    assert srig.membership(fence, 1) is None
