"""Ordering of delayed and out-of-order samples (decision 0012, refined by 0015).

- Positions are ordered by the GNSS `fix_time`, never by arrival or by the Pi clock.
- Battery, flags, and motion mode describe the tracker at send time, so they are applied only
  when `(key_ver, counter)` is newer than the last applied one.
- An `SOS` or `MAN_DOWN` alert clears only on a `STATUS` without the active flag whose
  `(key_ver, counter)` is newer than the newest copy of that event.

`TrackerModel` is the reference that Phase 6 checks the state service against, through the
ordering vectors.
"""

from dataclasses import dataclass, field
from enum import StrEnum

from fireteam_link.protocol.constants import (
    COMMS_LOSS_INTERVALS,
    COMMS_LOSS_JITTER_PCT,
    COMMS_LOSS_MARGIN_MS,
    STATUS_MOVING_MS,
    STATUS_STILL_MS,
    MsgType,
    StatusFlag,
)


class PositionOutcome(StrEnum):
    NO_FIX = "no_fix"  # marker and trail unchanged, geofences not evaluated
    NEW_LATEST = "new_latest"  # marker moves, trail point added, geofences evaluated
    SAME_SAMPLE = "same_sample"  # marker and trail unchanged
    LATE_SAMPLE = "late_sample"  # trail point inserted at its time only


def classify_position(current_fix_time: int | None, fix_time: int) -> PositionOutcome:
    """`fix_time` 0 means the message carries no valid sample."""
    if fix_time == 0:
        return PositionOutcome.NO_FIX
    if current_fix_time is None or fix_time > current_fix_time:
        return PositionOutcome.NEW_LATEST
    if fix_time == current_fix_time:
        return PositionOutcome.SAME_SAMPLE
    return PositionOutcome.LATE_SAMPLE


def comms_loss_threshold_ms(moving: bool) -> int:
    """`3 x interval x 1.1 + 2 s`, from the cadence implied by the last `MOVING` flag."""
    interval = STATUS_MOVING_MS if moving else STATUS_STILL_MS
    return COMMS_LOSS_INTERVALS * interval * COMMS_LOSS_JITTER_PCT // 100 + COMMS_LOSS_MARGIN_MS


@dataclass(frozen=True)
class Sample:
    """The fields of one authenticated `STATUS`, `SOS`, or `MAN_DOWN` that ordering looks at."""

    type: MsgType
    key_ver: int
    counter: int
    received_at_ms: int
    flags: StatusFlag
    fix_time: int
    lat_e7: int = 0
    lon_e7: int = 0
    battery_mv: int | None = None  # STATUS only
    event_id: int | None = None  # SOS and MAN_DOWN only


@dataclass(frozen=True)
class ApplyResult:
    position: PositionOutcome
    marker_moved: bool
    trail_point_added: bool
    geofences_evaluated: bool
    last_seen_refreshed: bool
    fields_applied: bool  # battery, flags, motion mode
    alerts_cleared: tuple[str, ...]


NO_FLAGS = StatusFlag(0)
_ACTIVE_FLAG = {"sos": StatusFlag.SOS_ACTIVE, "man_down": StatusFlag.MAN_DOWN_ACTIVE}


@dataclass
class TrackerModel:
    marker: tuple[int, int, int] | None = None  # fix_time, lat_e7, lon_e7
    trail: dict[int, tuple[int, int]] = field(default_factory=dict)  # fix_time -> lat, lon
    last_seen_at_ms: int | None = None
    last_applied: tuple[int, int] | None = None  # (key_ver, counter) behind the fields below
    battery_mv: int | None = None
    flags: StatusFlag = NO_FLAGS
    # kind -> (key_ver, counter) of the newest copy of the active event
    active_alerts: dict[str, tuple[int, int]] = field(default_factory=dict)

    def apply(self, s: Sample) -> ApplyResult:
        """Applies one authenticated, fresh message (it already passed the replay window)."""
        current = self.marker[0] if self.marker else None
        outcome = classify_position(current, s.fix_time)
        if outcome is PositionOutcome.NEW_LATEST:
            self.marker = (s.fix_time, s.lat_e7, s.lon_e7)
        added = outcome in (PositionOutcome.NEW_LATEST, PositionOutcome.LATE_SAMPLE)
        added = added and s.fix_time not in self.trail
        if added:
            self.trail[s.fix_time] = (s.lat_e7, s.lon_e7)

        self.last_seen_at_ms = s.received_at_ms  # only authenticated traffic reaches here
        order = (s.key_ver, s.counter)
        newer = self.last_applied is None or order > self.last_applied
        if newer:
            self.last_applied = order
            self.flags = s.flags
            if s.battery_mv is not None:
                self.battery_mv = s.battery_mv

        cleared: list[str] = []
        if s.type in (MsgType.SOS, MsgType.MAN_DOWN):
            kind = "sos" if s.type is MsgType.SOS else "man_down"
            newest = self.active_alerts.get(kind)
            if newest is None or order > newest:
                self.active_alerts[kind] = order
        elif s.type is MsgType.STATUS:
            for kind, newest in list(self.active_alerts.items()):
                if not s.flags & _ACTIVE_FLAG[kind] and order > newest:
                    del self.active_alerts[kind]
                    cleared.append(kind)

        return ApplyResult(
            position=outcome,
            marker_moved=outcome is PositionOutcome.NEW_LATEST,
            trail_point_added=added,
            geofences_evaluated=outcome is PositionOutcome.NEW_LATEST,
            last_seen_refreshed=True,
            fields_applied=newer,
            alerts_cleared=tuple(cleared),
        )
