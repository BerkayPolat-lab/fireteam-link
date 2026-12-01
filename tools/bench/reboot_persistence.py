"""P3-R09 on hardware: 20 reboots during live traffic reuse no counter and accept no replay.

Needs a provisioned tracker running the bench build and the gateway running its modem firmware,
with the tracker's key in the keystore. Each cycle waits for the tracker's traffic, sends it a
COMMAND and keeps the sealed packet, reboots the tracker from its console, and replays that
packet once it is back: the tracker must reject it as duplicate or stale and send no
COMMAND_ACK for it. Every uplink is decoded with the Phase 1 reference (decisions 0008, 0009,
0011, and 0037).
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path
from typing import Any

from _common import finish, open_gateway, parser, run

from fireteam_link.bench.air import DEFAULT_KEYSTORE, CommandPost, load_keystore
from fireteam_link.bench.phase3 import REBOOT_CRITERIA, REPLAY_REJECTIONS
from fireteam_link.bench.session import Session, Tracker, open_tracker
from fireteam_link.protocol.constants import MsgType
from fireteam_link.protocol.packet import CommandAckBody, parse_header

TRAFFIC_TIMEOUT_S = 150.0  # a still tracker reports every 54 to 66 s
ACK_TIMEOUT_S = 30.0


def add_air_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--keystore", type=Path, default=DEFAULT_KEYSTORE)
    p.add_argument("--net-id", type=int, required=True)


def main() -> int:
    p = parser("reboot_persistence", tracker=True, gateway=True)
    add_air_args(p)
    p.add_argument("--reboots", type=int, default=REBOOT_CRITERIA["reboots_min"])
    args = p.parse_args()

    dev_id, console, state = open_tracker(args.tracker)
    post = CommandPost(args.net_id, load_keystore(args.keystore))
    if dev_id not in post.keys:
        raise SystemExit(f"tracker {dev_id} is not enabled in {args.keystore}")
    tracker = Tracker(dev_id, console)
    session = Session(open_gateway(args), post, {dev_id: tracker})
    cmd_id = int(state["cmd_highest"]) + 1
    boot_of: dict[int, int] = {}  # the boot each uplink (by position) was heard in
    replays: list[dict[str, Any]] = []

    for boot in range(args.reboots + 1):
        start = time.monotonic()

        def reported(at: float = start) -> bool:
            return bool(session.from_tracker(dev_id, MsgType.STATUS, at))

        if not session.pump_until(reported, TRAFFIC_TIMEOUT_S):
            print(f"boot {boot}: no STATUS within {TRAFFIC_TIMEOUT_S:.0f} s")
        for i in range(len(boot_of), len(session.uplinks)):
            boot_of[i] = boot
        if boot == args.reboots:
            break
        command = post.command(dev_id, cmd_id, 1, f"REBOOT {boot + 1}")
        session.transmit(command)
        sent = time.monotonic()

        def acked(cmd: int = cmd_id, at: float = sent) -> bool:
            return any(
                isinstance(u.packet.body, CommandAckBody) and u.packet.body.cmd_id == cmd
                for u in session.from_tracker(dev_id, MsgType.COMMAND_ACK, at)
            )

        if not session.pump_until(acked, ACK_TIMEOUT_S):
            print(f"boot {boot}: command {cmd_id} was not acknowledged")
        session.pump(1.0)  # let the acknowledgment's log lines arrive before the reboot
        for i in range(len(boot_of), len(session.uplinks)):
            boot_of[i] = boot

        tracker.console.command("reboot")
        time.sleep(1.0)
        tracker.console.reopen()
        session.ask(dev_id, "stream health off")
        session.ask(dev_id, "log stream on")
        since_log = len(tracker.log)
        replayed_at = time.monotonic()
        session.transmit(command)
        counter = parse_header(command).counter

        def rejected(c: int = counter, mark: int = since_log) -> bool:
            return any(
                r["type"] == "COMMAND" and r["counter"] == c for r in tracker.lines(mark, "rx")
            )

        session.pump_until(rejected, ACK_TIMEOUT_S)
        session.pump(5.0)  # an acknowledgment would follow within the command jitter
        result = next(
            (str(r["result"]) for r in tracker.lines(since_log, "rx") if r["counter"] == counter),
            "not_heard",
        )
        acted = acked(cmd_id, replayed_at) or bool(
            [r for r in tracker.lines(since_log, "cmd") if r["cmd_id"] == cmd_id]
        )
        replays.append({"reboot": boot + 1, "result": result, "acted": acted})
        ok = result in REPLAY_REJECTIONS and not acted
        print(f"reboot {boot + 1}: replay {result}{'' if ok else ' (FAIL)'}")
        cmd_id += 1

    session.gateway.close()
    tracker.console.close()
    seen: set[bytes] = set()
    uplinks: list[list[int]] = []
    for i, u in enumerate(session.uplinks):
        if u.raw not in seen:  # the same packet heard twice is one transmission
            seen.add(u.raw)
            uplinks.append([u.packet.header.src, u.packet.header.counter, boot_of.get(i, 0)])
    measurements = {
        "reboots": len(replays),
        "uplinks": uplinks,
        "decode_failures": len(session.decode_failures),
        "replays": replays,
    }
    return finish("reboot_persistence", args, measurements)


if __name__ == "__main__":
    run(main)
