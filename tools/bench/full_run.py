"""P2-G1 full-phase run: every tracker peripheral at once, with packets forwarded to the Pi.

The tracker runs the field load (`mode load`: GNSS, the IMU at 50 Hz, battery readings, a bench
packet every 10 s, the backlight cycle) and the buzzer plays once a minute; press the buttons now
and then. The gateway forwards every packet to this computer. Health records from both boards are
judged by the criteria of decision 0030.

For the gate run the tracker must run on its LiPo pack. Keep its console connected through a
USB data cable with the power line cut (a "USB charge blocker"), so it does not charge.
"""

from __future__ import annotations

import argparse
import time
from typing import Any

from _common import finish, open_gateway, open_tracker, parser, run

from fireteam_link.bench.link import GatewayLink, Record, TrackerConsole
from fireteam_link.bench.packets import KIND_PERIODIC, BenchPacket, is_bench_packet

BUZZ_EVERY_S = 60


def stability_run(check: str, minutes: float, args: argparse.Namespace) -> int:
    tracker: TrackerConsole = open_tracker(args)
    gateway: GatewayLink = open_gateway(args)
    boot_id = gateway.hello.boot_id if gateway.hello else None
    tracker.ask("stream radio off", "ok")
    tracker.ask("stream inputs on", "ok")
    tracker.ask("mode load", "mode")
    tracker.ask("stream health on", "ok")
    gateway.records.clear()
    gateway.rx.clear()

    tracker_health: list[Record] = []
    boot_records = 0
    seqs: set[int] = set()
    start = time.monotonic()
    next_buzz = start + BUZZ_EVERY_S
    next_print = start + 60
    duration = minutes * 60
    while (now := time.monotonic()) - start < duration:
        gateway.poll(0.1)
        for r in tracker.records(0.1):
            if r["t"] == "health":
                tracker_health.append(r)
            elif r["t"] == "boot":
                boot_records += 1
        for rx in gateway.rx:
            if is_bench_packet(rx.packet):
                p = BenchPacket.decode(rx.packet)
                if p.kind == KIND_PERIODIC:
                    seqs.add(p.seq)
        gateway.rx.clear()
        if gateway.hello is not None and gateway.hello.boot_id != boot_id:
            boot_records += 1  # a new boot_id means the gateway restarted
            boot_id = gateway.hello.boot_id
        if now >= next_buzz:
            tracker.command("buzz message 1")
            next_buzz += BUZZ_EVERY_S
        if now >= next_print:
            print(f"  {int((now - start) / 60)} min: {len(seqs)} packets, {boot_records} resets")
            next_print += 60
    elapsed = time.monotonic() - start
    tracker.ask("stream health off", "ok")
    tracker.close()
    gateway.close()

    measurements: dict[str, Any] = {
        "duration_s": round(elapsed),
        "on_battery": args.on_battery,
        "boot_records": boot_records,
        "health": {
            "tracker": tracker_health,
            "gateway": [r for r in gateway.records if r["t"] == "health"],
        },
        "packets": {"expected": int(elapsed // 10) - 1, "received_at_pi": len(seqs)},
    }
    return finish(check, args, measurements)


def add_battery_flag(p: argparse.ArgumentParser) -> None:
    p.add_argument(
        "--on-battery",
        action="store_true",
        help="the tracker runs on its LiPo pack (required for the gate run)",
    )


def main() -> int:
    p = parser("full_run", tracker=True, gateway=True)
    add_battery_flag(p)
    p.add_argument("--minutes", type=float, default=30)
    args = p.parse_args()
    return stability_run("full_run", args.minutes, args)


if __name__ == "__main__":
    run(main)
