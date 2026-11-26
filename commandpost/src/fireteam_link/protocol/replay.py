"""Anti-replay sliding window, RFC 4303 style (decision 0009).

One window per device and direction: the highest accepted counter plus a 64-bit bitmap of the
64 counters at and below it. `check` never changes state, so it is safe before decryption;
`accept` runs only after the tag verified. The same structure serves the tracker's window over
accepted `cmd_id` values (decision 0011).
"""

from dataclasses import dataclass
from enum import StrEnum

from fireteam_link.protocol.constants import REPLAY_WINDOW

_MASK = (1 << REPLAY_WINDOW) - 1


class Replay(StrEnum):
    NEW = "new"
    DUPLICATE = "duplicate"
    STALE = "stale"


@dataclass
class ReplayWindow:
    highest: int = 0  # 0 before the first accepted value; values start at 1
    seen: int = 0  # bit i set: value (highest - i) was accepted
    size: int = REPLAY_WINDOW

    def check(self, value: int) -> Replay:
        if value == 0:
            return Replay.STALE
        if value > self.highest:
            return Replay.NEW
        age = self.highest - value
        if age >= self.size:
            return Replay.STALE
        return Replay.DUPLICATE if (self.seen >> age) & 1 else Replay.NEW

    def accept(self, value: int) -> None:
        if self.check(value) is not Replay.NEW:
            raise ValueError(f"accept() of a value that is not new: {value}")
        if value > self.highest:
            shift = value - self.highest
            self.seen = 0 if shift >= self.size else (self.seen << shift) & _MASK
            self.seen |= 1
            self.highest = value
        else:
            self.seen |= 1 << (self.highest - value)

    def check_and_accept(self, value: int) -> Replay:
        """Convenience for vectors: the verdict, and the value is marked when it was new."""
        verdict = self.check(value)
        if verdict is Replay.NEW:
            self.accept(value)
        return verdict
