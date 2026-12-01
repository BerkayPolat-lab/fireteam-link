"""Writes the synthetic IMU traces in this folder (decision 0038).

Each trace is a CSV of 50 Hz samples: `ax_mg,ay_mg,az_mg,gx_mdps,gy_mdps,gz_mdps`, or `fail` for
a failed read. The first line is `# expect: <outcome>`, which the p3_man_down_detector host test
checks after replaying the trace through the firmware detector: `alarm` (MAN_DOWN sent),
`countdown` (still counting down at the end), or `none` (back to monitoring, nothing sent).

Recorded traces from the bench go next to these with the same format. Run from this folder:
    python3 make_synthetic.py
"""

import math
import random
from pathlib import Path

RATE_HZ = 50


def walking(rng: random.Random, seconds: float) -> list[tuple[int, ...]]:
    rows = []
    for i in range(int(seconds * RATE_HZ)):
        t = i / RATE_HZ
        bounce = 250 * math.sin(2 * math.pi * 1.8 * t)
        rows.append((rng.randint(-60, 60), rng.randint(-60, 60), int(1000 + bounce),
                     rng.randint(-30000, 30000), rng.randint(-30000, 30000), 0))
    return rows


def lying_still(rng: random.Random, seconds: float) -> list[tuple[int, ...]]:
    return [(1000 + rng.randint(-8, 8), rng.randint(-8, 8), rng.randint(-8, 8),
             rng.randint(-1500, 1500), rng.randint(-1500, 1500), rng.randint(-1500, 1500))
            for _ in range(int(seconds * RATE_HZ))]


def impact(peak_mg: int) -> list[tuple[int, ...]]:
    # A short spike while tipping from upright onto the side.
    rows = []
    for k, scale in enumerate((0.4, 0.8, 1.0, 0.7, 0.3)):
        mg = int(peak_mg * scale)
        angle = math.radians(20 + 15 * k)
        rows.append((int(mg * math.sin(angle)), 0, int(mg * math.cos(angle)),
                     200000, 0, 0))
    return rows


def sitting_down_hard(rng: random.Random) -> list[tuple[int, ...]]:
    # A hard landing on a seat: an impact, but the torso stays upright.
    rows = [(0, 0, 3100, 0, 0, 0), (0, 0, 1800, 0, 0, 0)]
    rows += [(rng.randint(-10, 10), rng.randint(-10, 10), 1000 + rng.randint(-10, 10), 0, 0, 0)
             for _ in range(40 * RATE_HZ)]
    return rows


def write(name: str, expect: str, rows: list[tuple[int, ...]]) -> None:
    lines = [f"# expect: {expect}"] + [",".join(str(v) for v in r) for r in rows]
    Path(name).write_text("\n".join(lines) + "\n")


def main() -> None:
    rng = random.Random(20261127)
    write("synthetic_fall_to_alarm.csv", "alarm",
          walking(rng, 10) + impact(3400) + lying_still(rng, 50))
    write("synthetic_fall_then_get_up.csv", "none",
          walking(rng, 10) + impact(3000) + lying_still(rng, 10) + walking(rng, 20))
    write("synthetic_sit_down_hard.csv", "none", walking(rng, 5) + sitting_down_hard(rng))


if __name__ == "__main__":
    main()
