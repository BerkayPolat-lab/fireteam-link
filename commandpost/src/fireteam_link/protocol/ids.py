"""Logical message IDs on the Pi and the tracker (decision 0011).

- Urgent events are recorded once per `(dev_id, key_ver, event_id)`. A copy counts as a retry of
  a recorded event when the previous copy arrived less than 10 minutes earlier; otherwise it is a
  new event, which covers an ID reused after the 16-bit wrap.
- The outbox allocates `cmd_id` per recipient and `key_ver`, starting at 1, one per command.
- The tracker keeps a 64-entry window over accepted `cmd_id` values: a new ID is shown and
  acknowledged with result 0, anything else is acknowledged with result 1 and not shown again.
"""

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Final

from fireteam_link.protocol.constants import (
    COMMAND_ID_WINDOW,
    EVENT_RETRY_HORIZON_MS,
    CommandAckResult,
    MsgType,
)
from fireteam_link.protocol.replay import Replay, ReplayWindow

CMD_ID_MAX: Final = 0xFFFF
CMD_ID_WARN_REMAINING: Final = 1024


class UrgentVerdict(StrEnum):
    NEW_EVENT = "new_event"  # create the alert, then send EVENT_ACK
    RETRY = "retry"  # no new effect, send EVENT_ACK again


@dataclass
class _EventRecord:
    event_type: MsgType
    first_received_at_ms: int
    last_received_at_ms: int
    copies: int = 1


@dataclass
class UrgentEventRegistry:
    """Pi side of the recency rule, the shape of `record_urgent` in the security plan."""

    events: dict[tuple[int, int, int], _EventRecord] = field(default_factory=dict)

    def record(
        self, dev_id: int, key_ver: int, event_id: int, event_type: MsgType, received_at_ms: int
    ) -> UrgentVerdict:
        key = (dev_id, key_ver, event_id)
        row = self.events.get(key)
        if row is not None and received_at_ms - row.last_received_at_ms < EVENT_RETRY_HORIZON_MS:
            row.last_received_at_ms = received_at_ms
            row.copies += 1
            return UrgentVerdict.RETRY
        self.events[key] = _EventRecord(event_type, received_at_ms, received_at_ms)
        return UrgentVerdict.NEW_EVENT


class CommandIdsExhausted(Exception):
    """65,535 commands were sent to one tracker under one key; it needs re-provisioning."""


@dataclass
class CommandIdAllocator:
    """Outbox side: next `cmd_id` per `(dev_id, key_ver)`."""

    next_ids: dict[tuple[int, int], int] = field(default_factory=dict)

    def allocate(self, dev_id: int, key_ver: int) -> int:
        cmd_id = self.next_ids.get((dev_id, key_ver), 1)
        if cmd_id > CMD_ID_MAX:
            raise CommandIdsExhausted(f"device {dev_id} key_ver {key_ver}")
        self.next_ids[(dev_id, key_ver)] = cmd_id + 1
        return cmd_id

    def should_warn(self, dev_id: int, key_ver: int) -> bool:
        """True once fewer than 1,024 IDs remain, so re-provisioning is asked for in time."""
        remaining = CMD_ID_MAX + 1 - self.next_ids.get((dev_id, key_ver), 1)
        return remaining < CMD_ID_WARN_REMAINING


@dataclass(frozen=True)
class CommandOutcome:
    result: CommandAckResult
    show: bool


@dataclass
class TrackerCommandWindow:
    """Tracker side: the S3 window applied to `cmd_id`."""

    window: ReplayWindow = field(default_factory=lambda: ReplayWindow(size=COMMAND_ID_WINDOW))

    def receive(self, cmd_id: int) -> CommandOutcome:
        if self.window.check(cmd_id) is Replay.NEW:
            self.window.accept(cmd_id)
            return CommandOutcome(CommandAckResult.ACCEPTED, show=True)
        return CommandOutcome(CommandAckResult.DUPLICATE, show=False)

    def reset_for_new_key(self) -> None:
        self.window = ReplayWindow(size=COMMAND_ID_WINDOW)
