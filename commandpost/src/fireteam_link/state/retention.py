"""State-owned trail retention. Phase 6 can call purge_trails from its hourly worker."""

import argparse
import sqlite3
from pathlib import Path

from fireteam_link.protocol.constants import PI_PURGE_BATCH_ROWS, PI_TRAIL_RETENTION_DAYS
from fireteam_link.storage import connect, now_ms, transaction


def purge_trails(db: sqlite3.Connection, at_ms: int) -> int:
    """Purge one bounded batch, preserving current positions and producing no live deletes."""
    with transaction(db):
        result = db.execute(
            "DELETE FROM trail_points WHERE rowid IN (SELECT rowid FROM trail_points "
            "WHERE fix_time * 1000 < ? ORDER BY fix_time LIMIT ?)",
            (at_ms - PI_TRAIL_RETENTION_DAYS * 86_400_000, PI_PURGE_BATCH_ROWS),
        )
    return result.rowcount


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    args = parser.parse_args(argv)
    db = connect(args.db, "state")
    try:
        at_ms, total = now_ms(), 0
        while removed := purge_trails(db, at_ms):
            total += removed
        print(total)
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
