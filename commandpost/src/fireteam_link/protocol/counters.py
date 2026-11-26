"""Block reservation of counters and event IDs across restarts (decisions 0008, 0011).

This is a host model of the tracker's NVS logic, written so that a simulated power cut can stop
it at every storage step. `tests/protocol/test_counters.py` cuts power at each step in turn and
checks that no counter value or event ID is ever used twice under one `key_ver`.

NVS is modelled conservatively: `set` only stages a value and `commit` makes staged values
durable, so a power cut loses everything staged since the last commit.
"""

from collections.abc import Callable
from dataclasses import dataclass, field

from fireteam_link.protocol.constants import (
    COUNTER_BLOCK,
    COUNTER_REFILL_REMAINING,
    EVENT_ID_BLOCK,
    EVENT_ID_REFILL_REMAINING,
)

COUNTER_MAX = 0xFFFFFFFF
EVENT_ID_MAX = 0xFFFF


class PowerCut(Exception):
    """Raised by `FakeNvs` when the simulated supply drops."""


class CounterExhausted(Exception):
    """The uplink counter reached its limit; the tracker needs a new key."""


@dataclass
class FakeNvs:
    """Durable key-value store with explicit commit and a programmable power cut."""

    durable: dict[str, int] = field(default_factory=dict)
    staged: dict[str, int] = field(default_factory=dict)
    cut_at_step: int | None = None
    steps: int = 0

    def _step(self) -> None:
        self.steps += 1
        if self.cut_at_step is not None and self.steps == self.cut_at_step:
            self.staged.clear()
            raise PowerCut

    def get(self, key: str, default: int) -> int:
        return self.staged.get(key, self.durable.get(key, default))

    def set(self, key: str, value: int) -> None:
        self._step()
        self.staged[key] = value

    def commit(self) -> None:
        self._step()
        self.durable.update(self.staged)
        self.staged.clear()

    def reboot(self) -> None:
        self.staged.clear()
        self.cut_at_step = None


@dataclass
class UplinkCounter:
    """Mirrors `counter_init`, `reserve_block`, and `counter_take` in the security plan.

    `transmit` is called with every value the tracker puts on air; in the simulation it is also
    a step at which power can fail.
    """

    nvs: FakeNvs
    key_ver: int
    next: int = 0
    reserved: int = 0
    refill_requested: bool = False

    def init(self) -> None:
        stored_ver = self.nvs.get("key_ver", 0)
        if stored_ver == self.key_ver:
            mark = self.nvs.get("up_mark", 1)  # everything below mark may have been used
        else:
            # New key: reset the mark first, then record the version. A power cut between the
            # two writes only repeats this reset on the next boot, before anything is sent.
            mark = 1
            self.nvs.set("up_mark", 1)
            self.nvs.set("key_ver", self.key_ver)
            self.nvs.commit()
        self.next = mark
        self.reserved = mark
        self.reserve_block()

    def reserve_block(self) -> None:
        mark = min(self.reserved + COUNTER_BLOCK, COUNTER_MAX + 1)
        self.nvs.set("up_mark", mark)
        self.nvs.commit()  # durable before any value of the block is used
        self.reserved = mark
        self.refill_requested = False

    def take(self) -> int:
        if self.next > COUNTER_MAX:
            raise CounterExhausted
        if self.next >= self.reserved:
            self.reserve_block()  # rare: the background refill fell behind
        value = self.next
        self.next += 1
        if self.reserved - self.next < COUNTER_REFILL_REMAINING:
            self.refill_requested = True  # the app task reserves the next block off the TX path
        return value


def advance_event_id(event_id: int, n: int) -> int:
    """Event IDs run 1 to 65535 and wrap back to 1; 0 is never used."""
    return (event_id - 1 + n) % EVENT_ID_MAX + 1


def event_ids_between(start: int, end: int) -> int:
    """How many IDs `start` must advance to reach `end` in the 1 to 65535 cycle."""
    return (end - start) % EVENT_ID_MAX


@dataclass
class EventIds:
    """Mirrors `event_id_take` and its block reservation (decision 0011).

    Taking an ID never waits for flash. If a block write fails, the event is still sent with the
    next ID in RAM, because an SOS must never be delayed or blocked by storage.
    """

    nvs: FakeNvs
    key_ver: int
    next: int = 0
    reserved: int = 0
    refill_requested: bool = False

    def init(self) -> None:
        if self.nvs.get("ev_key_ver", 0) == self.key_ver:
            mark = self.nvs.get("ev_mark", 1)
        else:
            mark = 1
            self.nvs.set("ev_mark", 1)
            self.nvs.set("ev_key_ver", self.key_ver)
            self.nvs.commit()
        self.next = mark
        self.reserved = mark
        self.reserve_block()

    def reserve_block(self, write_ok: Callable[[], bool] = lambda: True) -> bool:
        mark = advance_event_id(self.reserved, EVENT_ID_BLOCK)
        if not write_ok():
            return False  # storage failed: keep going from RAM, retry the refill later
        self.nvs.set("ev_mark", mark)
        self.nvs.commit()
        self.reserved = mark
        self.refill_requested = False
        return True

    def take(self) -> int:
        event_id = self.next
        self.next = advance_event_id(self.next, 1)
        if event_ids_between(self.next, self.reserved) < EVENT_ID_REFILL_REMAINING:
            self.refill_requested = True
        return event_id
