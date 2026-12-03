"""The Phase 6 gate mission: three trackers for two hours on an accelerated clock.

`Mission` scripts what the trackers do, second by second, with `FakeTracker` building every
packet, so the counters, event IDs, flags, and fixes are the ones real traffic would carry. A
`Driver` delivers the packets to the state service:

- `BusDriver` (gate item 1, isolated): an ingest double decodes each packet with the Phase 1
  reference, commits the `packets` row, and publishes the bus message through the in-memory
  broker; no ingest and no MQTT broker run.
- `BrokerDriver` in `test_mission_broker.py` (gate item 2): fake-tracker, the fake gateway, the
  Phase 5 ingest, and a real Mosquitto broker.

The mission touches every rule of the phase (times are minutes:seconds from the start):

- Last-seen, battery, and motion mode: every status; batteries drop every 10 minutes.
- Late relayed status: T3, heard only through relay T1, sends at 12:00; it arrives 25 s late.
- Urgent copy with an older fix: T3's SOS attempt 3 (40:06) arrives at 40:16.
- No-fix updates: T2 loses GNSS from 10:00 to 16:00 while walking into the rally fence.
- One alert per event and an acknowledgment request per copy: T1's SOS at 20:00 (4 copies),
  T3's SOS at 40:00 (4, one late), T2's man-down at 60:00 (5, one late).
- Event ID wrap and reuse: T1's IDs run 65535 (20:00), 1 (50:00), then 65535 again (80:00).
- Alert clearing: each wearer clears the alarm with a status a few minutes later.
- Communications loss at 10 s: T1 is silent from 35:00 and T3 from 100:00, both moving.
- Communications loss at 60 s: T1 is silent from 90:00 while still; T3 is silent from 115:00.
- Cadence change: T3 stops at 20:00, and its still statuses more than 35 s apart raise nothing.
- Convex fence: the rally fence; T1 starts inside (first fix) and leaves, T2 enters after its
  GNSS outage, T3 crosses it.
- Concave fence and boundary: T1 stands on the compound's notch floor, walks into the notch and
  back onto the floor, and enters the east arm on its wall.
- Fence drawn around a tracker: the checkpoint around T2 at 35:00.
- Fence edited: the rally fence moves away from T2 at 70:00; T2 then walks back into it.
- Fence deleted: the compound at 95:00; T3 then walks through its area.
- Rejected traffic: seeded forged, mismatched, unknown, and repeated messages.
"""

import random
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import partial
from itertools import pairwise
from typing import Any, Protocol

from fireteam_link.fake_tracker import FakeTracker, Fix
from fireteam_link.protocol.constants import STATUS_MOVING_MS, STATUS_STILL_MS, MsgType
from tests.state.harness import KEY_VER, START_MS, rectangle

MISSION_S = 2 * 3600
START_S = START_MS // 1000
SEED = 1

type Position = tuple[int, int]  # lat_e7, lon_e7
type Waypoints = list[tuple[int, Position]]  # seconds from the start, position

# Places (lat_e7, lon_e7).
RALLY_CENTRE: Position = (405_000_000, -740_000_000)
WEST: Position = (405_020_000, -740_030_000)
BAR: Position = (405_000_000, -739_950_000)  # in the south bar of the compound
NOTCH_FLOOR: Position = (405_010_000, -739_950_000)  # on the compound's boundary
NOTCH: Position = (405_020_000, -739_950_000)  # in the notch: inside the hull, outside the fence
EAST_ARM: Position = (405_020_000, -739_935_000)
NORTH: Position = (405_050_000, -739_950_000)
RALLY_WEST: Position = (405_000_000, -740_008_000)  # inside the rally fence, west of the checkpoint
SW_FAR: Position = (404_980_000, -740_030_000)
SW_NEAR: Position = (404_980_000, -740_020_000)
SOUTH_OF_BAR: Position = (404_980_000, -739_950_000)

RALLY = rectangle(-74.0010, 40.4990, -73.9990, 40.5010)
RALLY_EDITED = rectangle(-74.0006, 40.4990, -73.9990, 40.5010)
CHECKPOINT = rectangle(-74.0005, 40.4995, -73.9995, 40.5005)
COMPOUND = [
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

ITINERARIES: dict[int, Waypoints] = {
    1: [
        (0, RALLY_CENTRE),
        (600, RALLY_CENTRE),
        (1200, BAR),
        (1400, BAR),
        (1500, NOTCH_FLOOR),
        (1600, NOTCH_FLOOR),
        (1700, NOTCH),
        (1900, NOTCH_FLOOR),
        (2000, NOTCH_FLOOR),
        (2300, EAST_ARM),
        (6000, EAST_ARM),
        (6600, NORTH),
    ],
    2: [
        (0, WEST),
        (300, WEST),
        (900, RALLY_CENTRE),
        (2700, RALLY_CENTRE),
        (3000, RALLY_WEST),
        (4500, RALLY_WEST),
        (4800, RALLY_CENTRE),
    ],
    3: [
        (0, SW_FAR),
        (1200, SW_NEAR),
        (1800, SW_NEAR),
        (2400, RALLY_CENTRE),
        (3000, SOUTH_OF_BAR),
        (4000, SOUTH_OF_BAR),
        (4600, BAR),
        (5800, BAR),
        (6400, NORTH),
    ],
}
SILENT: dict[int, list[tuple[int, int]]] = {  # out of range: transmissions are lost
    1: [(2100, 2190), (5400, 5700)],
    3: [(6000, 6060), (6900, MISSION_S)],
}
NO_GNSS: dict[int, list[tuple[int, int]]] = {2: [(600, 960)]}
RELAYED = {3: 1}  # T3 is heard only through T1
# (tracker, start second, kind, attempt seconds, attempt held back by seconds, clear second)
EVENTS: list[tuple[int, int, MsgType, tuple[int, ...], dict[int, int], int]] = [
    (1, 1200, MsgType.SOS, (0, 2, 6, 14), {}, 1380),
    (3, 2400, MsgType.SOS, (0, 2, 6, 14), {2: 10}, 2600),
    (1, 3000, MsgType.SOS, (0, 2), {}, 3100),
    (2, 3600, MsgType.MAN_DOWN, (0, 2, 6, 14, 29), {2: 14}, 3780),
    (1, 4800, MsgType.SOS, (0, 2, 6), {}, 4900),
]
REUSE_EVENT_ID = {(1, 4800): 0xFFFF}  # T1's sequence has come round to 65535 again
HELD_STATUS = {3: (720, 25)}  # T3's first status from 12:00 on arrives 25 s late


def locate(waypoints: Waypoints, t: int) -> tuple[Position, bool]:
    """Position at second `t`, interpolated between waypoints, and whether the tracker moves."""
    if t < waypoints[0][0]:
        return waypoints[0][1], False
    for (t0, (a0, b0)), (t1, (a1, b1)) in pairwise(waypoints):
        if t0 <= t < t1:
            f = t - t0
            moving = (a0, b0) != (a1, b1)
            return (a0 + (a1 - a0) * f // (t1 - t0), b0 + (b1 - b0) * f // (t1 - t0)), moving
    return waypoints[-1][1], False


def _within(windows: list[tuple[int, int]], t: int) -> bool:
    return any(a <= t < b for a, b in windows)


class Driver(Protocol):
    """Delivers the mission to the state service and reports what it did."""

    def now(self, t_s: int) -> None: ...  # sets the fake clock to `t_s` after the start
    def transmit(self, packet: bytes, relay: int | None) -> None: ...
    def inject_invalid(self, rng: random.Random) -> None: ...
    def fence(self, ring: list[tuple[float, float]], ident: int | None, name: str) -> int: ...
    def delete_fence(self, ident: int) -> None: ...
    def tick(self) -> None: ...
    def restart(self, crash: bool) -> None: ...


@dataclass
class Mission:
    driver: Driver
    seed: int = SEED
    restarts: dict[int, bool] = field(default_factory=dict)  # second -> crash mid-transaction
    invalid_rate: float = 0.01

    def __post_init__(self) -> None:
        self.rng = random.Random(self.seed)
        self.attack_rng = random.Random(self.seed + 1000)
        self.trackers = {
            1: FakeTracker(1, KEY_VER, next_event_id=0xFFFF, battery_mv=4100),
            2: FakeTracker(2, KEY_VER, battery_mv=4000),
            3: FakeTracker(3, KEY_VER, battery_mv=3950),
        }
        self.next_send = {dev: 0 for dev in self.trackers}
        self.was_moving = dict.fromkeys(self.trackers, False)
        self.held: list[tuple[int, int, bytes]] = []  # due second, dev, packet
        self.hold_status = dict(HELD_STATUS)
        self.fences: dict[str, int] = {}
        self.actions: dict[int, list[Callable[[], None]]] = {}
        self._script()

    # Script ------------------------------------------------------------------------------------

    def at(self, t: int, action: Callable[[], None]) -> None:
        self.actions.setdefault(t, []).append(action)

    def _script(self) -> None:
        self.at(0, lambda: self._fence("Rally", RALLY))
        self.at(0, lambda: self._fence("Compound", COMPOUND))
        self.at(2100, lambda: self._fence("Checkpoint", CHECKPOINT))
        self.at(4200, lambda: self._fence("Rally", RALLY_EDITED, edit=True))
        self.at(5700, lambda: self.driver.delete_fence(self.fences["Compound"]))
        for dev, start, kind, attempts, held, clear in EVENTS:
            reuse = REUSE_EVENT_ID.get((dev, start))
            self.at(start, partial(self._start_event, dev, kind, reuse))
            for n, offset in enumerate(attempts):
                self.at(start + offset, partial(self._attempt, dev, kind, held.get(n)))
            self.at(clear, partial(self._clear, dev, kind))
        for dev, t in ((1, 600), (2, 1200), (3, 1800)):
            for minute in range(t, MISSION_S, 600):
                self.at(minute, partial(self._drain_battery, dev))

    def _fence(self, name: str, ring: list[tuple[float, float]], edit: bool = False) -> None:
        self.fences[name] = self.driver.fence(ring, self.fences[name] if edit else None, name)

    def _start_event(self, dev: int, kind: MsgType, reuse: int | None) -> None:
        if reuse is not None:
            self.trackers[dev].next_event_id = reuse
        self.trackers[dev].start_event(kind)

    def _attempt(self, dev: int, kind: MsgType, held_s: int | None) -> None:
        self._send(dev, self.trackers[dev].urgent_attempt(kind), held_s)

    def _clear(self, dev: int, kind: MsgType) -> None:
        self.trackers[dev].clear(kind)
        self._status(dev)  # a state change sends a status at once (spec 8)

    def _drain_battery(self, dev: int) -> None:
        self.trackers[dev].battery_mv -= 10

    # Radio -------------------------------------------------------------------------------------

    def _send(self, dev: int, packet: bytes, held_s: int | None = None) -> None:
        if _within(SILENT.get(dev, []), self.t):
            return
        if held_s:
            self.held.append((self.t + held_s, dev, packet))
        else:
            self.driver.transmit(packet, RELAYED.get(dev))

    def _status(self, dev: int) -> None:
        (lat, lon), moving = locate(ITINERARIES[dev], self.t)
        fix = None
        if not _within(NO_GNSS.get(dev, []), self.t):
            fix = Fix(START_S + self.t - 1, lat, lon, 140 if moving else 0, 9, 10)
        packet = self.trackers[dev].status(fix, moving=moving)
        interval = STATUS_MOVING_MS if moving else STATUS_STILL_MS
        jitter = self.rng.uniform(-0.1, 0.1)  # spec 8: +-10%
        self.next_send[dev] = self.t + round(interval * (1 + jitter) / 1000)
        held = None
        if dev in self.hold_status and self.t >= self.hold_status[dev][0]:
            held = self.hold_status.pop(dev)[1]
        self._send(dev, packet, held)

    # Run ---------------------------------------------------------------------------------------

    def run(self) -> None:
        for t in range(MISSION_S + 1):
            self.t = t
            self.driver.now(t)
            if t in self.restarts:
                self.driver.restart(self.restarts[t])
            for action in self.actions.get(t, []):
                action()
            for dev in self.trackers:
                _, moving = locate(ITINERARIES[dev], t)
                started = moving and not self.was_moving[dev]
                self.was_moving[dev] = moving
                if t >= self.next_send[dev] or started:
                    self._status(dev)
            for due, dev, packet in [h for h in self.held if h[0] == t]:
                self.held.remove((due, dev, packet))
                self.driver.transmit(packet, RELAYED.get(dev))
            if self.attack_rng.random() < self.invalid_rate:
                self.driver.inject_invalid(self.attack_rng)
            self.driver.tick()
        assert not self.held
        assert not self.hold_status


def restart_points(seed: int, count: int = 8) -> dict[int, bool]:
    """Seeded restart seconds; every other one kills the service inside a transaction."""
    rng = random.Random(seed)
    seconds = sorted(rng.sample(range(1, MISSION_S), count))
    return {t: i % 2 == 1 for i, t in enumerate(seconds)}


def alert_log(db: Any) -> list[dict[str, Any]]:
    """The alert log in mission time: milliseconds and fix seconds from the start."""
    names = {r["geofence_id"]: r["name"] for r in db.execute("SELECT * FROM geofences")}
    out = []
    for r in db.execute("SELECT * FROM alerts ORDER BY alert_id"):
        out.append(
            {
                "id": r["alert_id"],
                "kind": r["kind"],
                "dev": r["dev_id"],
                "raised_ms": r["raised_at_ms"] - START_MS,
                "cleared_ms": None if r["cleared_at_ms"] is None else r["cleared_at_ms"] - START_MS,
                "key_ver": r["key_ver"],
                "event_id": r["event_id"],
                "fence": names.get(r["geofence_id"]),
                "fix_s": None if r["fix_time"] is None else r["fix_time"] - START_S,
                "lat_e7": r["lat_e7"],
                "lon_e7": r["lon_e7"],
            }
        )
    return out
