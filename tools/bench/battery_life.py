"""P2-R05 battery-life check: log every bench packet at the gateway until the trackers stop.

1. Charge each tracker's pack to full, unplug USB, and let it boot: the bring-up firmware starts
   in `mode load`, the field load of decision 0026.
2. Log at the gateway until every tracker has gone silent:
       battery_life.py log --gateway PORT --log build/bench/battery-life.jsonl
3. Measure the average current under the same load (10 minutes, power profiler in ammeter mode on
   the battery lead), then judge and save the result:
       battery_life.py finish --log build/bench/battery-life.jsonl --operator NAME
The result is each tracker's uptime in its last logged packet.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import asdict
from pathlib import Path

from _common import ask, ask_number, finish, run

from fireteam_link.bench.link import GatewayLink
from fireteam_link.bench.packets import KIND_PERIODIC, BenchPacket, is_bench_packet


def log(args: argparse.Namespace) -> int:
    path = Path(args.log)
    path.parent.mkdir(parents=True, exist_ok=True)
    link = GatewayLink(args.gateway)
    print(f"Logging bench packets to {path}; stop with Ctrl+C once every tracker is silent.")
    last: dict[int, float] = {}
    with path.open("a") as out:
        try:
            while True:
                link.poll(1.0)
                for rx in link.rx:
                    if not is_bench_packet(rx.packet):
                        continue
                    p = BenchPacket.decode(rx.packet)
                    entry = {"utc": time.time(), "rssi_x10": rx.rssi_dbm_x10, **asdict(p)}
                    out.write(json.dumps(entry) + "\n")
                    last[p.sender] = time.time()
                link.rx.clear()
                out.flush()
        except KeyboardInterrupt:
            pass
    for sender, at in sorted(last.items()):
        print(f"sender {sender}: last packet {time.ctime(at)}")
    return 0


def last_uptimes(path: Path) -> dict[int, int]:
    """Each sender's highest uptime in periodic packets since its last boot."""
    best: dict[int, int] = {}
    for line in path.read_text().splitlines():
        p = json.loads(line)
        if p["kind"] != KIND_PERIODIC:
            continue
        sender, uptime = p["sender"], p["uptime_ms"]
        if uptime < best.get(sender, 0) - 60_000:
            best[sender] = uptime  # the tracker rebooted: a run starts again from its boot
        else:
            best[sender] = max(best.get(sender, 0), uptime)
    return best


def finish_run(args: argparse.Namespace) -> int:
    uptimes = last_uptimes(Path(args.log))
    trackers = []
    for sender, uptime in sorted(uptimes.items()):
        name = ask(f"Name of the tracker with sender byte {sender} (blank to leave it out):")
        if name:
            trackers.append({"id": name, "sender": sender, "last_packet_uptime_ms": uptime})
            print(f"  {name}: {uptime / 3_600_000:.2f} h")
    current = {
        "ma": ask_number("Average current under the field load, mA:"),
        "minutes": ask_number("Length of that measurement, minutes:"),
    }
    return finish("battery_life", args, {"trackers": trackers, "average_current": current})


def main() -> int:
    p = argparse.ArgumentParser(description="P2-R05: runtime on the LiPo pack")
    p.add_argument("action", choices=["log", "finish"])
    p.add_argument("--log", required=True, help="JSON lines file of received packets")
    p.add_argument("--gateway", help="gateway USB port (log)")
    p.add_argument("--operator", help="who ran the check (finish)")
    p.add_argument("--tracker-board", default="Wireless Tracker V2")
    p.add_argument("--notes", default="")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    if args.action == "log":
        if not args.gateway:
            p.error("log needs --gateway")
        return log(args)
    if not args.operator:
        p.error("finish needs --operator")
    return finish_run(args)


if __name__ == "__main__":
    run(main)
