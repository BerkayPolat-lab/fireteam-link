"""Load an integer GNSS recording. Replay preserves sample times unless explicitly rebased."""

import json
from pathlib import Path

from fireteam_link.fake_tracker.tracker import Fix


def read_track(path: Path) -> list[Fix]:
    data = json.loads(path.read_text())
    if not isinstance(data, list) or not data:
        raise ValueError("track must be a nonempty JSON array")
    limits = {
        "fix_time": (1, 2**32 - 1),
        "lat_e7": (-900_000_000, 900_000_000),
        "lon_e7": (-1_800_000_000, 1_800_000_000),
    }
    points: list[Fix] = []
    for index, row in enumerate(data, 1):
        if not isinstance(row, dict) or set(row) != limits.keys():
            raise ValueError(f"track point {index} must have fix_time, lat_e7 and lon_e7")
        if any(
            type(row[key]) is not int or not lo <= row[key] <= hi
            for key, (lo, hi) in limits.items()
        ):
            raise ValueError(f"track point {index} contains an invalid value")
        if points and row["fix_time"] <= points[-1].fix_time:
            raise ValueError(f"track point {index} is not later than its predecessor")
        points.append(Fix(**row))
    return points
