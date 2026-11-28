"""P3-G1: one hour of three trackers and the gateway, with scripted events (decision 0042).

Needs three provisioned trackers running the bench build (sdkconfig.bench), each with its own
key in the keystore, and the gateway running its modem firmware, all on the Pi's USB ports.
Keep the trackers still on the bench, in range of one another and of the gateway.

The last tracker named is forced into relay-only mode for the whole run: it ignores downlinks
heard directly, and the harness discards its uplinks heard directly, so its traffic in both
directions must go through the others. On that schedule the harness then:

- holds SOS on the first tracker and acknowledges it, then clears it with a 3 s hold;
- injects a fall on the second tracker and cancels the countdown;
- injects a fall on the relay-only tracker and lets it become an alarm, acknowledged through a
  relay, then clears it;
- sends each tracker a command, then the same command again (a duplicate);
- replays every downlink sent so far and checks that no tracker reacts.

At the end it copies every tracker's log over USB and checks cadence, counters, and that each
STATUS the Pi decoded matches a transmission in its sender's log.
"""

from __future__ import annotations

import argparse
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from _common import finish, open_gateway, run
from reboot_persistence import add_air_args
from tracker_log import dump

from fireteam_link.analysis.tracker_log import LogFormatError, load_dir
from fireteam_link.bench.air import CommandPost, load_keystore
from fireteam_link.bench.criteria import CHECKS
from fireteam_link.bench.phase3 import (
    GATE_CRITERIA,
    REPLAY_REJECTIONS,
    reused_counters,
    status_intervals,
)
from fireteam_link.bench.session import Session, Tracker, open_tracker
from fireteam_link.protocol.constants import MsgType
from fireteam_link.protocol.packet import CommandAckBody, parse_header

UPRIGHT = "imu set 0 0 1000"
LYING = "imu set 1000 0 0"
IMPACT = "imu impact 3200"
# Start times of the scripted steps, in seconds from the start of the run.
SCHEDULE = {
    "sos": 120,
    "man_down_cancel": 360,
    "man_down_expiry": 600,
    "commands": 900,
    "replay": 1200,
}
FALL_TO_COUNTDOWN_S = 60.0  # stillness takes 30 s after the impact
COUNTDOWN_TO_ALARM_S = 40.0  # the countdown lasts 15 s; relays and retries add the rest
REPLAY_REJECTIONS_SEEN = REPLAY_REJECTIONS | {"relay_only_drop"}

Scenario = dict[str, Any]


def outcome(name: str, problems: list[str], **detail: Any) -> Scenario:
    passed = not problems
    print(f"{name}: {'pass' if passed else 'FAIL'}{'' if passed else ': ' + '; '.join(problems)}")
    return {"name": name, "passed": passed, "detail": "; ".join(problems), **detail}


def expect_rows(tracker: Tracker, since: int, rows: list[str]) -> list[str]:
    seen = tracker.rows(since)
    return [
        f"tracker {tracker.dev_id} logged no {row} (rows {seen})" for row in rows if row not in seen
    ]


def sos(s: Session, t: Tracker) -> Scenario:
    mark, start = len(t.log), time.monotonic()
    s.ask(t.dev_id, "btn sos hold")
    problems: list[str] = []
    if not s.pump_until(lambda: bool(s.from_tracker(t.dev_id, MsgType.SOS, start)), 30):
        problems.append("no SOS reached the command post")
    acked_at = time.monotonic()
    s.pump(30)
    late = [u for u in s.from_tracker(t.dev_id, MsgType.SOS, acked_at + 5)]
    if late:
        problems.append(f"{len(late)} SOS attempts after the acknowledgment")
    if not any(r["matched"] == 1 for r in t.lines(mark, "event_ack")):
        problems.append("no matched event_ack in the log")
    s.ask(t.dev_id, "btn user hold")
    s.pump(3)
    problems += expect_rows(t, mark, ["S1", "S4", "S6"])
    return outcome("sos", problems, tracker=t.dev_id)


def fall(s: Session, t: Tracker) -> None:
    s.ask(t.dev_id, UPRIGHT)
    s.pump(3)
    s.ask(t.dev_id, IMPACT)
    s.ask(t.dev_id, LYING)


def man_down_cancel(s: Session, t: Tracker) -> Scenario:
    mark, start = len(t.log), time.monotonic()
    fall(s, t)
    problems: list[str] = []
    if not s.pump_until(lambda: "M7" in t.rows(mark), FALL_TO_COUNTDOWN_S):
        problems.append("the countdown did not start")
    s.ask(t.dev_id, "btn user short")
    s.pump(5)
    s.ask(t.dev_id, "imu live")
    problems += expect_rows(t, mark, ["M1", "M3", "M7", "M9"])
    if s.from_tracker(t.dev_id, MsgType.MAN_DOWN, start):
        problems.append("a cancelled countdown sent MAN_DOWN")
    return outcome("man_down_cancel", problems, tracker=t.dev_id)


def man_down_expiry(s: Session, t: Tracker) -> Scenario:
    mark, start = len(t.log), time.monotonic()
    fall(s, t)
    problems: list[str] = []
    arrived = s.pump_until(
        lambda: bool(s.from_tracker(t.dev_id, MsgType.MAN_DOWN, start)),
        FALL_TO_COUNTDOWN_S + COUNTDOWN_TO_ALARM_S,
    )
    if not arrived:
        problems.append("no MAN_DOWN reached the command post")
    elif all(
        u.packet.header.hop_count == 0 for u in s.from_tracker(t.dev_id, MsgType.MAN_DOWN, start)
    ):
        problems.append("MAN_DOWN arrived only directly")
    s.pump_until(lambda: any(r["matched"] == 1 for r in t.lines(mark, "event_ack")), 60)
    s.ask(t.dev_id, "btn user hold")
    s.pump(3)
    s.ask(t.dev_id, "imu live")
    problems += expect_rows(t, mark, ["M1", "M3", "M7", "M11", "M13", "M15"])
    return outcome("man_down_expiry", problems, tracker=t.dev_id)


def command_acks(s: Session, dev_id: int, cmd_id: int, since: float) -> list[int]:
    return [
        int(u.packet.body.result)
        for u in s.from_tracker(dev_id, MsgType.COMMAND_ACK, since)
        if isinstance(u.packet.body, CommandAckBody) and u.packet.body.cmd_id == cmd_id
    ]


def commands(s: Session, cmd_ids: dict[int, int]) -> Scenario:
    problems: list[str] = []
    for dev_id, t in s.trackers.items():
        mark, cmd_id = len(t.log), cmd_ids[dev_id]
        for attempt, want in ((1, 0), (2, 1)):
            sent = time.monotonic()
            s.transmit(s.post.command(dev_id, cmd_id, attempt, f"BENCH {cmd_id} TO T{dev_id:02d}"))

            def answered(d: int = dev_id, c: int = cmd_id, at: float = sent) -> bool:
                return bool(command_acks(s, d, c, at))

            if not s.pump_until(answered, 45):
                problems.append(f"tracker {dev_id}: attempt {attempt} not acknowledged")
            elif want not in command_acks(s, dev_id, cmd_id, sent):
                problems.append(
                    f"tracker {dev_id}: attempt {attempt} acknowledged without result {want}"
                )
        new = [r for r in t.lines(mark, "cmd") if r["cmd_id"] == cmd_id and r["new"] == 1]
        if len(new) != 1:
            problems.append(f"tracker {dev_id}: command presented {len(new)} times")
    return outcome("commands", problems)


def replay(s: Session) -> Scenario:
    marks = {d: len(t.log) for d, t in s.trackers.items()}
    start = time.monotonic()
    captured = list(s.sent)
    for packet in captured:
        s.transmit(packet)
        s.pump(2)
    s.pump(30)
    problems: list[str] = []
    reactions = 0
    for dev_id, t in s.trackers.items():
        acted = (
            t.lines(marks[dev_id], "cmd")
            + t.lines(marks[dev_id], "event_ack")
            + t.lines(marks[dev_id], "state")
        )
        acked = s.from_tracker(dev_id, MsgType.COMMAND_ACK, start)
        reactions += len(acted) + len(acked)
        if acted or acked:
            problems.append(
                f"tracker {dev_id} reacted: {[r.kind for r in acted]}, {len(acked)} acks"
            )
    for packet in captured:
        h = parse_header(packet)
        t = s.trackers[h.dst]
        results = {
            str(r["result"])
            for r in t.lines(marks[h.dst], "rx")
            if r["counter"] == h.counter and r["src"] == 0
        }
        if not results & REPLAY_REJECTIONS_SEEN:
            problems.append(
                f"tracker {h.dst} logged no rejection of counter {h.counter} ({results})"
            )
    return outcome("replay", problems, replayed=len(captured), reactions=reactions)


def relay_only(s: Session, t: Tracker) -> Scenario:
    relayed = [
        u for u in s.uplinks if u.packet.header.src == t.dev_id and u.packet.header.hop_count > 0
    ]
    dropped_downlinks = [r for r in t.log if r.kind == "rx" and r["result"] == "relay_only_drop"]
    problems: list[str] = []
    if len(relayed) < 10:
        problems.append(f"only {len(relayed)} of its uplinks came through a relay")
    if not dropped_downlinks:
        problems.append("it never dropped a downlink heard directly")
    return outcome(
        "relay_only",
        problems,
        tracker=t.dev_id,
        relayed_uplinks=len(relayed),
        direct_uplinks_discarded=s.dropped_direct,
        direct_downlinks_dropped=len(dropped_downlinks),
    )


def guarded(name: str, step: Callable[[], Scenario]) -> Scenario:
    try:
        return step()
    except (TimeoutError, RuntimeError) as exc:
        return outcome(name, [f"{type(exc).__name__}: {exc}"])


def main() -> int:
    spec = CHECKS["phase3_gate"]
    p = argparse.ArgumentParser(description=f"{spec.requirement}: {spec.title}")
    p.add_argument(
        "--tracker", action="append", required=True, help="a tracker console port (three)"
    )
    p.add_argument("--gateway", required=True)
    p.add_argument("--minutes", type=float, default=GATE_CRITERIA["duration_s_min"] / 60)
    p.add_argument("--logs", type=Path, required=True, help="folder for the copied tracker logs")
    p.add_argument("--tracker-board", default="Wireless Tracker V2")
    p.add_argument("--gateway-board", default="WiFi LoRa 32 V4.3")
    p.add_argument("--operator", required=True)
    p.add_argument("--notes", default="")
    p.add_argument("--dry-run", action="store_true")
    add_air_args(p)
    args = p.parse_args()

    post = CommandPost(args.net_id, load_keystore(args.keystore))
    trackers: dict[int, Tracker] = {}
    cmd_ids: dict[int, int] = {}
    for port in args.tracker:
        dev_id, console, state = open_tracker(port)
        if dev_id not in post.keys:
            raise SystemExit(f"tracker {dev_id} on {port} is not enabled in the keystore")
        console.ask("log clear", "ok")
        trackers[dev_id] = Tracker(dev_id, console)
        cmd_ids[dev_id] = int(state["cmd_highest"]) + 1
    order = list(trackers.values())
    relay_tracker = order[-1]
    session = Session(open_gateway(args), post, trackers, relay_only=relay_tracker.dev_id)
    session.ask(relay_tracker.dev_id, "relay_only on")

    steps: dict[str, Callable[[], Scenario]] = {
        "sos": lambda: sos(session, order[0]),
        "man_down_cancel": lambda: man_down_cancel(session, order[1 % len(order)]),
        "man_down_expiry": lambda: man_down_expiry(session, relay_tracker),
        "commands": lambda: commands(session, cmd_ids),
        "replay": lambda: replay(session),
    }
    scenarios: list[Scenario] = []
    start = time.monotonic()
    duration = args.minutes * 60
    pending = dict(SCHEDULE)
    next_print = start + 60
    while (elapsed := time.monotonic() - start) < duration:
        due = [name for name, at in pending.items() if elapsed >= at]
        for name in due:
            del pending[name]
            scenarios.append(guarded(name, steps[name]))
        session.pump(0.5)
        if time.monotonic() >= next_print:
            next_print += 60
            heard, rejects = len(session.uplinks), len(session.decode_failures)
            print(f"{elapsed / 60:.0f} min: {heard} uplinks, {rejects} rejects")
    scenarios.append(relay_only(session, relay_tracker))
    session.ask(relay_tracker.dev_id, "relay_only off")
    duration_s = time.monotonic() - start

    cadence: dict[str, Any] = {}
    log_errors: list[str] = []
    logged: dict[int, set[int]] = {}
    for dev_id, t in trackers.items():
        folder = args.logs / f"tracker-{dev_id:02d}"
        dump(t.console, folder)
        log_errors += [f"tracker {dev_id}: {e}" for e in t.log_errors]
        try:
            records = load_dir(folder)
        except LogFormatError as exc:
            log_errors.append(f"tracker {dev_id}: {exc}")
            continue
        cadence[str(dev_id)] = status_intervals(records)
        logged[dev_id] = {
            int(r["counter"])
            for r in records
            if r.kind == "tx" and r["type"] == "STATUS" and r["result"] == "ok"
        }
        t.console.close()
    session.gateway.close()

    statuses = [u for u in session.uplinks if u.packet.header.type == MsgType.STATUS]
    mismatches = sum(
        1 for u in statuses if u.packet.header.counter not in logged.get(u.packet.header.src, set())
    )
    measurements = {
        "duration_s": round(duration_s, 1),
        "trackers": sorted(trackers),
        "relay_only": relay_tracker.dev_id,
        "uplinks": len(session.uplinks),
        "decode_failures": len(session.decode_failures),
        "decode_failure_samples": session.decode_failures[:10],
        "counter_reuse": len(
            reused_counters(
                (u.packet.header.src, u.packet.header.counter, u.raw) for u in session.uplinks
            )
        ),
        "status_mismatches": mismatches,
        "cadence": cadence,
        "scenarios": scenarios,
        "replay_reactions": sum(s.get("reactions", 0) for s in scenarios if s["name"] == "replay"),
        "log_errors": log_errors,
    }
    return finish("phase3_gate", args, measurements)


if __name__ == "__main__":
    run(main)
