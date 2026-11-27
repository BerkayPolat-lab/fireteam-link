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
    p.add_argument(
        "--phase3",
        action="store_true",
        help="record the run as P3-G2 (the smoke test on the Phase 3 firmware)",
    )
    args = p.parse_args()
    return stability_run("smoke_phase3" if args.phase3 else "smoke", MINUTES, args)


if __name__ == "__main__":
    run(main)
