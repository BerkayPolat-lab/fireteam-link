"""Simulated trackers and gateway on a pseudo-terminal that the real ingest service opens.

The tool plays the gateway's end of the USB serial link: ingest opens the printed port (or the
`--link` symlink) with `--port`, and the tool answers `HELLO_REQ` and `RADIO_TX` and sends
`RADIO_RX` frames from the simulated trackers. Nothing is sent until ingest asks for `HELLO`.
"""

import argparse
import contextlib
import json
import os
import select
import signal
import sys
import threading
import time
import tty
from pathlib import Path

from fireteam_link.fake_tracker.scenario import ATTACKS, Scenario, ScenarioConfig, keystore

STOP = threading.Event()
LINGER_S = 0.5  # time after --duration for ingest to read what is still in flight


def now_ms() -> int:
    return time.time_ns() // 1_000_000


def _pairs(values: list[str], what: str) -> dict[int, int]:
    """`3:1` or `2@30` pairs as integers."""
    out: dict[int, int] = {}
    for value in values:
        left, sep, right = value.replace("@", ":").partition(":")
        if not sep:
            raise SystemExit(f"{what} must look like A:B, got {value!r}")
        out[int(left)] = int(right)
    return out


def config_from(args: argparse.Namespace) -> ScenarioConfig:
    attacks: dict[str, int] = {}
    for value in args.attack:
        kind, sep, seconds = value.partition("@")
        if not sep or kind not in ATTACKS:
            raise SystemExit(f"--attack must be KIND@SECONDS with KIND in {ATTACKS}")
        attacks[kind] = round(float(seconds) * 1000)
    trackers = tuple(int(d) for d in args.trackers.split(","))
    try:
        return ScenarioConfig(
            trackers=trackers,
            relays=_pairs(args.relay, "--relay"),
            still=frozenset(int(d) for d in args.still),
            key_ver=args.key_ver,
            net_id=args.net_id,
            sos={d: s * 1000 for d, s in _pairs(args.sos, "--sos").items()},
            man_down={d: s * 1000 for d, s in _pairs(args.man_down, "--man-down").items()},
            attacks=attacks,
            time_scale=args.time_scale,
            downlink_loss=args.downlink_loss,
            seed=args.seed,
        )
    except ValueError as exc:
        raise SystemExit(str(exc)) from exc


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trackers", default="1,2,3", help="comma-separated tracker IDs")
    p.add_argument(
        "--relay", action="append", default=[], metavar="DEV:RELAY", help="DEV heard via RELAY"
    )
    p.add_argument(
        "--still", action="append", default=[], metavar="DEV", help="DEV reports every 60 s"
    )
    p.add_argument("--sos", action="append", default=[], metavar="DEV@S", help="SOS at S seconds")
    p.add_argument("--man-down", action="append", default=[], metavar="DEV@S")
    p.add_argument(
        "--attack",
        action="append",
        default=[],
        metavar="KIND@S",
        help=f"inject KIND every S seconds; KIND is one of {', '.join(ATTACKS)}",
    )
    p.add_argument(
        "--downlink-loss", type=float, default=0.0, help="chance a downlink is lost on air"
    )
    p.add_argument("--net-id", type=int, default=1)
    p.add_argument("--key-ver", type=int, default=1)
    p.add_argument("--time-scale", type=float, default=1.0, help="10 runs ten times faster")
    p.add_argument("--duration", type=float, default=0, help="seconds after HELLO; 0 runs forever")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--link", type=Path, help="symlink to create for the port")
    p.add_argument("--keystore-out", type=Path, help="write ingest's keystore (test keys) here")
    p.add_argument("--summary", type=Path, help="write the run summary as JSON here")
    return p.parse_args(argv)


def run(args: argparse.Namespace) -> dict[str, object]:
    config = config_from(args)
    if args.keystore_out:
        args.keystore_out.write_text(json.dumps(keystore(config), indent=2) + "\n")
        args.keystore_out.chmod(0o600)
    scenario = Scenario(config)
    master, slave = os.openpty()
    tty.setraw(slave)  # no echo or line editing before ingest opens the port
    port = os.ttyname(slave)
    if args.link:
        args.link.unlink(missing_ok=True)
        args.link.symlink_to(port)
    print(f"fake gateway on {args.link or port}", flush=True)
    started: int | None = None
    finishing = False
    stop_at = 0.0
    try:
        while not STOP.is_set():
            readable, _, _ = select.select([master], [], [], 0.01)
            out = b""
            if readable:
                try:
                    data = os.read(master, 4096)
                except OSError:  # nobody has the port open
                    time.sleep(0.05)
                    continue
                out += scenario.receive(data)
                if started is None and scenario.gateway.hello_requests:
                    started = now_ms()
                    scenario.start(started)
            if started is not None and not finishing:
                out += scenario.step(now_ms())
                if args.duration and now_ms() - started >= args.duration * 1000:
                    # Stop transmitting, but keep answering until ingest has read the rest.
                    finishing = True
                    stop_at = time.monotonic() + LINGER_S
            if finishing and time.monotonic() >= stop_at:
                STOP.set()
            if out:
                # Dropped like a gateway's output when its USB host has gone away.
                with contextlib.suppress(OSError):
                    os.write(master, out)
    finally:
        os.close(master)
        os.close(slave)
        if args.link:
            args.link.unlink(missing_ok=True)
    summary = scenario.summary()
    if args.summary:
        args.summary.write_text(json.dumps(summary, indent=2) + "\n")
    return summary


def main() -> None:
    args = parse_args()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: STOP.set())
    json.dump(run(args), sys.stdout, indent=2)
    print()


if __name__ == "__main__":
    main()
