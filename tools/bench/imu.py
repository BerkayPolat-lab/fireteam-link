"""P2-R02 IMU bench check: at rest, six orientations, and a disconnected sensor (decision 0024)."""

from __future__ import annotations

from typing import Any

from _common import ask_yes, finish, mean, open_tracker, parser, run

SAMPLE_S = 3
ORIENTATIONS = {
    "+x": "the board's X arrow pointing up",
    "-x": "the board's X arrow pointing down",
    "+y": "the board's Y arrow pointing up",
    "-y": "the board's Y arrow pointing down",
    "+z": "lying flat, sensor face up",
    "-z": "lying flat, sensor face down",
}


def average(records: list[dict[str, Any]]) -> tuple[list[int], list[int]]:
    good = [r for r in records if r["t"] == "imu" and r["ok"]]
    if not good:
        raise RuntimeError("no good IMU readings; check the wiring (decision 0021)")
    accel = [round(mean(r[k] for r in good)) for k in ("ax", "ay", "az")]
    gyro = [round(mean(r[k] for r in good)) for k in ("gx", "gy", "gz")]
    return accel, gyro


def main() -> int:
    args = parser("imu", tracker=True, gateway=False).parse_args()
    console = open_tracker(args)
    console.ask("stream imu on", "ok")

    ask_yes("Lay the tracker flat and still on the bench, sensor face up. Ready?")
    rest_accel, rest_gyro = average(console.records(SAMPLE_S))
    print(f"At rest: accel {rest_accel} mg, gyro {rest_gyro} mdps")

    orientations = []
    for label, how in ORIENTATIONS.items():
        ask_yes(f"Hold the tracker still with {how}. Ready?")
        accel, _ = average(console.records(SAMPLE_S))
        print(f"  {label}: {accel} mg")
        orientations.append({"label": label, "accel_mg": accel})

    console.ask("stream imu off", "ok")
    ask_yes("Unplug the MPU-6050's SDA wire. Done?")
    failures = [r for r in console.records(2) if r["t"] == "imu" and not r["ok"]]
    ask_yes("Plug SDA back in. Done?")
    console.records(2)
    recovered = console.ask("imu", "imu")
    console.close()

    first_fault = next((r["fails"] for r in failures if r["fault"]), 0)
    return finish(
        "imu",
        args,
        {
            "rest": {"accel_mg": rest_accel, "gyro_mdps": rest_gyro},
            "orientations": orientations,
            "disconnect": {
                "failed_reads_seen": len(failures),
                "failed_read_max_us": max((r["read_us"] for r in failures), default=0),
                "fault_after_reads": first_fault,
                "recovered": bool(recovered["ok"]),
            },
        },
    )


if __name__ == "__main__":
    run(main)
