"""A state-service process that stops inside a transaction so a test can kill it there.

Usage: `python killed_writer.py <db> <now_ms> uplink <topic> <payload-json>` or
`python killed_writer.py <db> <now_ms> tick`. The process applies the operation with the real
`State` code, and once it has written the tracker row inside the open transaction (after the
trail point, urgent event, and alert rows), it prints `in-transaction` and waits to be killed.
"""

import json
import sys
import time

from fireteam_link.bus import MemoryBroker, Message
from fireteam_link.state.core import State
from fireteam_link.storage import connect


class PausedState(State):
    def _tracker_change(self, dev: int, now: int) -> None:
        super()._tracker_change(dev, now)
        assert self.db.in_transaction
        print("in-transaction", flush=True)
        time.sleep(60)
        raise SystemExit("not killed")


def main(argv: list[str]) -> None:
    db_path, now = argv[0], int(argv[1])
    db = connect(db_path, "state")
    state = PausedState(db, MemoryBroker().client("state"), lambda: now)
    if argv[2] == "uplink":
        state.uplink(Message(argv[3], json.loads(argv[4]), 1, False))
    else:
        state.tick()


if __name__ == "__main__":
    main(sys.argv[1:])
