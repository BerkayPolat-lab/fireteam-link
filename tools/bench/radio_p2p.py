"""P2-R07 point-to-point radio check: 100 packets each way, both configuration dumps, and the
conducted power of each board (decision 0028).

Place the boards across a room (5 to 10 m, no line-of-sight obstruction needed), both with
antennas fitted. The conducted power is measured separately through a fixed attenuator and typed
in when the script asks.
"""

from __future__ import annotations

import time
from typing import Any

from _common import PI_SENDER, ask_number, finish, open_gateway, open_tracker, parser, run

from fireteam_link.bench.link import GatewayLink, Record, TrackerConsole
from fireteam_link.bench.packets import KIND_COMMANDED, BenchPacket, is_bench_packet

PACKETS = 100
INTERVAL_S = 0.5


def pump(tracker: TrackerConsole, gateway: GatewayLink, seconds: float) -> list[Record]:
    """Reads both boards for `seconds`, returning the tracker's records."""
    records: list[Record] = []
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        gateway.poll(0.05)
        records += tracker.records(0.05)
    return records


def tracker_to_gateway(tracker: TrackerConsole, gateway: GatewayLink) -> dict[str, Any]:
    gateway.rx.clear()
    tracker.command(f"radio send {PACKETS} {int(INTERVAL_S * 1000)}")
    done = False
    deadline = time.monotonic() + PACKETS * INTERVAL_S * 3 + 30
    while not done and time.monotonic() < deadline:
        for r in pump(tracker, gateway, 0.5):
            done = done or (r["t"] == "ok" and r.get("cmd") == "radio send done")
    pump(tracker, gateway, 2)
    seen: dict[int, tuple[float, float]] = {}
    for rx in gateway.rx:
        if is_bench_packet(rx.packet):
            p = BenchPacket.decode(rx.packet)
            if p.kind == KIND_COMMANDED and p.sender != PI_SENDER and p.seq not in seen:
                seen[p.seq] = (rx.rssi_dbm_x10 / 10, rx.snr_db_x4 / 4)
    return {
        "sent": PACKETS,
        "received": len(seen),
        "rssi_dbm": [v[0] for v in seen.values()],
        "snr_db": [v[1] for v in seen.values()],
    }


def gateway_to_tracker(tracker: TrackerConsole, gateway: GatewayLink) -> dict[str, Any]:
    records: list[Record] = []
    statuses: dict[int, int] = {}
    for seq in range(1, PACKETS + 1):
        packet = BenchPacket(PI_SENDER, KIND_COMMANDED, seq, 0, 0, 0, 0, 0, 0)
        gateway.transmit(seq, packet.encode())
        records += pump(tracker, gateway, INTERVAL_S)
    records += pump(tracker, gateway, 2)
    for ref, result in gateway.results.items():
        statuses[ref] = int(result.status)
    seen: dict[int, tuple[float, float]] = {}
    for r in records:
        if r["t"] != "rx" or r["crc_error"]:
            continue
        data = bytes.fromhex(r["data"])
        if is_bench_packet(data):
            p = BenchPacket.decode(data)
            if p.sender == PI_SENDER and p.seq not in seen:
                seen[p.seq] = (r["rssi_x10"] / 10, r["snr_x4"] / 4)
    return {
        "sent": PACKETS,
        "received": len(seen),
        "rssi_dbm": [v[0] for v in seen.values()],
        "snr_db": [v[1] for v in seen.values()],
        "tx_not_ok": sum(1 for s in statuses.values() if s != 0),
    }


def gateway_dump(gateway: GatewayLink) -> Record:
    gateway.records.clear()
    gateway.wait_hello()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline:
        gateway.poll(0.1)
        dumps = [r for r in gateway.records if r["t"] == "radio"]
        if dumps:
            return dumps[-1]
    raise TimeoutError("no radio record from the gateway")


def main() -> int:
    args = parser("radio_p2p", tracker=True, gateway=True).parse_args()
    tracker = open_tracker(args)
    gateway = open_gateway(args)
    tracker.ask("mode idle", "mode")
    tracker.ask("stream radio on", "ok")

    print(f"Tracker to gateway: {PACKETS} packets ...")
    up = tracker_to_gateway(tracker, gateway)
    print(f"  {up['received']}/{PACKETS}")
    print(f"Gateway to tracker: {PACKETS} packets ...")
    down = gateway_to_tracker(tracker, gateway)
    print(f"  {down['received']}/{PACKETS}")

    tracker.command("radio dump")
    tracker_dump = tracker.read_until(lambda r: r["t"] == "radio", 3)
    if tracker_dump is None:
        raise TimeoutError("no radio record from the tracker")
    dumps = {"tracker": tracker_dump, "gateway": gateway_dump(gateway)}
    tracker.ask("mode load", "mode")
    tracker.close()
    gateway.close()

    print("Conducted power at the antenna port, through the attenuator (decision 0028).")
    power = {
        "tracker": ask_number("Tracker, dBm:"),
        "gateway": ask_number("Gateway, dBm:"),
    }
    tolerance = ask_number("Power meter or SDR tolerance, dB:")
    return finish(
        "radio_p2p",
        args,
        {
            "directions": {"tracker_to_gateway": up, "gateway_to_tracker": down},
            "dumps": dumps,
            "conducted_power_dbm": power,
            "power_tolerance_db": tolerance,
        },
    )


if __name__ == "__main__":
    run(main)
