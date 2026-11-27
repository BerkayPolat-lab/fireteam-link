"""P2-G2 bench smoke test: the 5 minute version of the full-phase run, with the same criteria.

Later gates rerun this whenever firmware changes. It can run on USB power.
"""

from __future__ import annotations

from _common import parser, run
from full_run import add_battery_flag, stability_run

MINUTES = 5


def main() -> int:
    p = parser("smoke", tracker=True, gateway=True)
    add_battery_flag(p)
    return stability_run("smoke", MINUTES, p.parse_args())


if __name__ == "__main__":
    run(main)
