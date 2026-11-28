"""Shared helpers for the Phase 2 bench scripts (see README.md)."""

from __future__ import annotations

import argparse
import statistics
import sys
from collections.abc import Callable, Iterable
from typing import Any

from fireteam_link.bench.criteria import CHECKS
from fireteam_link.bench.link import GatewayLink, TrackerConsole
from fireteam_link.bench.results import build_result, write_result

# Sender byte the Pi puts in bench packets it transmits through the gateway; a tracker's own
# sender byte is the last byte of its MAC address, which is never 0xFE on Espressif parts.
PI_SENDER = 0xFE


def parser(check: str, *, tracker: bool, gateway: bool) -> argparse.ArgumentParser:
    spec = CHECKS[check]
    p = argparse.ArgumentParser(description=f"{spec.requirement}: {spec.title}")
    if tracker:
        p.add_argument("--tracker", required=True, help="tracker console port")
        p.add_argument("--tracker-board", default="Wireless Tracker V2")
    if gateway:
        p.add_argument("--gateway", required=True, help="gateway USB port")
        p.add_argument("--gateway-board", default="WiFi LoRa 32 V4.3")
    p.add_argument("--operator", required=True, help="who ran the check")
    p.add_argument("--notes", default="")
    p.add_argument("--dry-run", action="store_true", help="print the result instead of saving it")
    return p


def open_tracker(args: argparse.Namespace) -> TrackerConsole:
    console = TrackerConsole(args.tracker)
    console.ask("stream health off", "ok")
    return console


def open_gateway(args: argparse.Namespace) -> GatewayLink:
    link = GatewayLink(args.gateway)
    hello = link.wait_hello()
    print(f"gateway boot_id {hello.boot_id:08x}, firmware {hello.fw_major}.{hello.fw_minor}")
    return link


def boards(args: argparse.Namespace) -> dict[str, str]:
    out = {}
    if getattr(args, "tracker_board", None):
        out["tracker"] = args.tracker_board
    if getattr(args, "gateway_board", None):
        out["gateway"] = args.gateway_board
    return out


def ask(question: str) -> str:
    return input(f"{question} ").strip()


def ask_number(question: str) -> float:
    while True:
        try:
            return float(ask(question))
        except ValueError:
            print("Enter a number.")


def ask_yes(question: str) -> bool:
    return ask(f"{question} [y/n]").lower().startswith("y")


def mean(values: Iterable[float]) -> float:
    items = list(values)
    return statistics.fmean(items) if items else 0.0


def finish(check: str, args: argparse.Namespace, measurements: dict[str, Any]) -> int:
    """Judges the measurements, saves the result file, and returns the exit status."""
    result = build_result(
        check,
        boards=boards(args),
        measurements=measurements,
        operator=args.operator,
        notes=args.notes,
    )
    print(f"{check}: {result['verdict'].upper()}")
    for reason in result["reasons"]:
        print(f"  - {reason}")
    if args.dry_run:
        import json

        print(json.dumps(result, indent=2))
    else:
        print(f"Saved {write_result(result)}")
    return 0 if result["verdict"] == "pass" else 1


def run(main: Callable[[], int]) -> None:
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("Interrupted; no result saved.")
