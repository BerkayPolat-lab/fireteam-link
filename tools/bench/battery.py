"""P2-R04 battery reading check against a multimeter (decision 0025).

Power the tracker's battery input from an adjustable bench supply at three voltages, then from
the LiPo pack, and measure each with a multimeter on the battery pads.
"""

from __future__ import annotations

from _common import ask, ask_number, finish, mean, open_tracker, parser, run

READINGS_PER_POINT = 3


def main() -> int:
    args = parser("battery", tracker=True, gateway=False).parse_args()
    console = open_tracker(args)
    points = []
    while True:
        source = ask("Source for the next point: supply, pack, or blank to finish:")
        if not source:
            break
        if source not in ("supply", "pack"):
            continue
        meter_mv = round(ask_number("Multimeter reading on the battery pads, in volts:") * 1000)
        readings = [console.ask("bat", "bat") for _ in range(READINGS_PER_POINT)]
        reported = round(mean(r["mv"] for r in readings))
        print(f"  tracker reports {reported} mV, meter {meter_mv} mV")
        points.append(
            {
                "source": source,
                "meter_mv": meter_mv,
                "reported_mv": reported,
                "raw_mv": round(mean(r["raw_mv"] for r in readings)),
                "calibrated": bool(readings[-1]["calibrated"]),
            }
        )
    console.close()
    return finish("battery", args, {"points": points})


if __name__ == "__main__":
    run(main)
