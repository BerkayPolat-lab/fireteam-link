"""P2-R01 GNSS bench check: five cold starts, accuracy against a phone, and no stale fix indoors.

Run outdoors with open sky, then indoors when the script asks (decision 0023).
"""

from __future__ import annotations

import statistics

from _common import ask_number, ask_yes, finish, open_tracker, parser, run

COLD_STARTS = 5
POWER_OFF_S = 30  # long enough for the receiver to lose its almanac on Vext without a backup cell
FIX_TIMEOUT_S = 300
POSITION_SAMPLES_S = 60
INDOOR_SETTLE_S = 120
INDOOR_SAMPLES_S = 120


def main() -> int:
    args = parser("gnss", tracker=True, gateway=False).parse_args()
    console = open_tracker(args)
    console.ask("mode idle", "mode")

    starts: list[float] = []
    for i in range(COLD_STARTS):
        print(f"Cold start {i + 1}/{COLD_STARTS}: receiver off for {POWER_OFF_S} s ...")
        console.command(f"gnss restart {POWER_OFF_S}")
        ttff = console.read_until(lambda r: r["t"] == "gnss_ttff", POWER_OFF_S + FIX_TIMEOUT_S)
        if ttff is None:
            print(f"  no fix within {FIX_TIMEOUT_S} s")
            starts.append(float(FIX_TIMEOUT_S))
        else:
            starts.append(round(ttff["ms"] / 1000, 1))
            print(f"  fix after {starts[-1]} s")
    bound = round(2 * statistics.median(starts), 1)

    print(f"Recording the position for {POSITION_SAMPLES_S} s; keep the tracker still.")
    console.ask("stream gnss on", "ok")
    fixes = [r for r in console.records(POSITION_SAMPLES_S) if r["t"] == "gnss" and r["fix"]]
    if not fixes:
        print("No fix while recording the position.")
        return 1
    lat_e7 = int(statistics.median(r["lat"] for r in fixes))
    lon_e7 = int(statistics.median(r["lon"] for r in fixes))
    print(f"Tracker median position: {lat_e7 / 1e7:.7f}, {lon_e7 / 1e7:.7f}")
    ref_lat = ask_number("Phone reference latitude (decimal degrees, same spot):")
    ref_lon = ask_number("Phone reference longitude (decimal degrees):")

    if not ask_yes("Move the tracker deep indoors (no window view). Ready?"):
        return 1
    print(f"Waiting {INDOOR_SETTLE_S} s, then recording for {INDOOR_SAMPLES_S} s ...")
    console.records(INDOOR_SETTLE_S)
    indoor = [r for r in console.records(INDOOR_SAMPLES_S) if r["t"] == "gnss"]
    console.ask("stream gnss off", "ok")
    console.close()

    return finish(
        "gnss",
        args,
        {
            "cold_starts_s": starts,
            "power_off_s": POWER_OFF_S,
            "ttff_bound_s": bound,
            "outdoor": {
                "lat_e7": lat_e7,
                "lon_e7": lon_e7,
                "samples": len(fixes),
                "hdop_x10_median": statistics.median(r["hdop"] for r in fixes),
                "sats_median": statistics.median(r["sats"] for r in fixes),
                "reference_lat": ref_lat,
                "reference_lon": ref_lon,
            },
            "indoor": {
                "records": len(indoor),
                "fix_records": sum(1 for r in indoor if r["fix"]),
            },
        },
    )


if __name__ == "__main__":
    run(main)
