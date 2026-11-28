"""Pass criteria for the Phase 3 bench checks (docs/phase3-tracker-firmware-plan.md, section 4).

Like the Phase 2 criteria, each check judges the raw measurements in its result file, both when
the bench script records it and again when the test report re-checks it (decision 0031). The
helpers that turn tracker logs and captured packets into measurements live here too, so they are
tested on the host against the sample log the tracker core writes.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from fireteam_link.analysis.tracker_log import LogRecord, boots
from fireteam_link.bench.spec import CheckSpec, Evaluation, Measurements
from fireteam_link.protocol import constants as k

REPO = Path(__file__).resolve().parents[4]
VECTORS = REPO / "protocol/test-vectors"

# --- Status cadence from a tracker log (P3-R03) ---------------------------------------------

# Lines after which the next STATUS is a state-change report (sent within 0 to 500 ms) rather
# than a scheduled one, so the interval around them says nothing about the cadence.
_STATE_CHANGE_KINDS = frozenset(
    {"boot", "state_error", "state", "motion", "fault", "event_ack", "cmd"}
)


def status_intervals(records: Iterable[LogRecord]) -> dict[str, list[float]]:
    """Seconds between consecutive scheduled STATUS attempts, by motion mode.

    Every attempt counts, including ones skipped for a busy channel, because a skip keeps the
    schedule. An interval is left out when a state change (a state row, a motion, fault, or flag
    change, an acknowledgment, a command, or a reboot) falls inside it.
    """
    out: dict[str, list[float]] = {"still": [], "moving": []}
    for boot in boots(records):
        moving = False
        last_ms: int | None = None
        low: int | None = None
        valid: int | None = None
        for r in boot:
            changed = r.kind in _STATE_CHANGE_KINDS
            if r.kind == "motion":
                moving = r["moving"] == 1
            elif r.kind == "bat":
                changed = low is not None and r["low"] != low
                low = int(r["low"])
            elif r.kind == "fix":
                changed = valid is not None and r["valid"] != valid
                valid = int(r["valid"])
            if changed:
                last_ms = None
            elif r.kind == "tx" and r["type"] == "STATUS":
                if last_ms is not None:
                    out["moving" if moving else "still"].append((r.ms - last_ms) / 1000)
                last_ms = r.ms
    return out


def _bounds(base_ms: int) -> tuple[float, float]:
    spread = base_ms * k.STATUS_JITTER_PCT / 100
    return (base_ms - spread) / 1000, (base_ms + spread) / 1000


CADENCE_BOUNDS = {"still": _bounds(k.STATUS_STILL_MS), "moving": _bounds(k.STATUS_MOVING_MS)}
CADENCE_INSIDE_MIN = 0.99
CADENCE_SAMPLES_MIN = 20


def evaluate_cadence(intervals: Mapping[str, Sequence[float]]) -> Evaluation:
    """Scheduled intervals fall inside the decided bounds, and the jitter varies."""
    reasons: list[str] = []
    for mode, (low, high) in CADENCE_BOUNDS.items():
        values = list(intervals.get(mode, []))
        if mode == "still" and len(values) < CADENCE_SAMPLES_MIN:
            reasons.append(f"{len(values)} still intervals, need {CADENCE_SAMPLES_MIN}")
            continue
        if not values:
            continue
        inside = sum(1 for v in values if low <= v <= high) / len(values)
        if inside < CADENCE_INSIDE_MIN:
            reasons.append(
                f"{mode}: {inside:.1%} of {len(values)} intervals inside {low:g} to {high:g} s"
            )
        if len(values) >= 3 and len({round(v, 1) for v in values}) == 1:
            reasons.append(
                f"{mode}: every interval is {values[0]:g} s, so the jitter is not random"
            )
    return not reasons, reasons


# --- P3-R01 crypto vectors on the hardware AES path ------------------------------------------

# Negative vectors whose reason the board's `open` command decides: the header checks and the
# tag. The others need the receiver's keystore and windows and are covered by the host tests.
BOARD_REASONS = frozenset(
    {
        "truncated",
        "trailing_bytes",
        "unsupported_version",
        "unknown_type",
        "reserved_bits",
        "hop_fields",
        "wrong_network",
        "auth_failed",
    }
)


def _load(name: str) -> Any:
    return json.loads((VECTORS / name).read_text())


def crypto_cases_expected() -> dict[str, int]:
    """How many cases of each set the board must answer, from the committed vectors."""
    packets = _load("packets.json")
    return {
        "seal": len(packets["positive"]),
        "open": len(packets["positive"]),
        "negative": sum(1 for v in packets["negative"] if v["expected_reason"] in BOARD_REASONS),
        "relay_metadata": len(packets["relay_metadata"]),
        "cross_key": len(packets["cross_key"]),
        "nonce": len(_load("nonces.json")["vectors"]),
    }


CRYPTO_CRITERIA: dict[str, Any] = {
    "aes_path": "CONFIG_MBEDTLS_HARDWARE_AES and CONFIG_MBEDTLS_HARDWARE_GCM in the image",
    "cases": "every positive vector sealed and opened byte for byte, every nonce vector, every "
    "relay-metadata and cross-key vector, and every negative vector decided by the header "
    "checks or the tag, with the named reason",
    "host_only_reasons": "sender_or_direction, duplicate, stale, body_invalid (p3_common_vectors)",
}


Ask = Callable[[str, str], Mapping[str, Any]]


def run_crypto_vectors(ask: Ask) -> list[dict[str, Any]]:
    """Sends every vector to the board through `ask(command, record_type)` and judges each answer.

    The board (firmware/common/test_apps/crypto_vectors) answers `seal`, `open`, and `nonce`
    with firmware/common's code; the comparison happens here, against the committed vectors.
    """
    cases: list[dict[str, Any]] = []

    def case(set_name: str, name: str, ok: bool, detail: str) -> None:
        cases.append({"set": set_name, "name": name, "ok": ok, "detail": "" if ok else detail})

    packets = _load("packets.json")
    for v in packets["positive"]:
        packet = bytes.fromhex(v["packet_hex"])
        aad = packet[:8].hex()
        sealed = ask(f"seal {v['key_hex']} {v['nonce_hex']} {aad} {v['plaintext_hex']}", "seal")
        case("seal", v["name"], sealed["out"] == packet[k.HEADER_LEN :].hex(), str(sealed["out"]))
        opened = ask(f"open {v['header']['net_id']} {v['key_hex']} {v['packet_hex']}", "open")
        ok = opened["result"] == "ok" and opened["plaintext"] == v["plaintext_hex"]
        case("open", v["name"], ok, f"{opened['result']} {opened['plaintext']}")
    for v in packets["negative"]:
        if v["expected_reason"] in BOARD_REASONS:
            net_id = v.get("expected_net_id")
            opened = ask(
                f"open {-1 if net_id is None else net_id} {v['key_hex']} {v['packet_hex']}", "open"
            )
            case(
                "negative",
                v["name"],
                opened["result"] == v["expected_reason"],
                str(opened["result"]),
            )
    # Header changes that a relay must not make break the tag: checked on the tag alone, as the
    # host test does, because most of them would fail the header checks first.
    for group in ("relay_metadata", "cross_key"):
        for i, v in enumerate(packets[group]):
            packet = bytes.fromhex(v["packet_hex"])
            direction = v.get("direction") or (
                "UPLINK" if packet[0] & 0x1F in k.UPLINK_TYPES else "DOWNLINK"
            )
            answer = ask(
                f"tag {int(k.Direction[direction])} {v['key_hex']} {v['packet_hex']}", "tag"
            )
            want = "ok" if v["expected"] == "accepted" else v["expected"]
            case(
                group,
                v.get("name", f"{group}_{i}"),
                answer["result"] == want,
                str(answer["result"]),
            )
    for v in _load("nonces.json")["vectors"]:
        direction = int(k.Direction[v["direction"]])
        got = ask(f"nonce {direction} {v['net_id']} {v['src']} {v['dst']} {v['counter']}", "nonce")
        case("nonce", v["note"], got["nonce"] == v["nonce_hex"], str(got["nonce"]))
    return cases


def evaluate_crypto(m: Measurements) -> Evaluation:
    reasons: list[str] = []
    if m.get("hw_aes") != 1 or m.get("hw_gcm") != 1:
        reasons.append("the image does not use the AES peripheral for GCM")
    cases = m.get("cases", [])
    counts: dict[str, int] = defaultdict(int)
    for case in cases:
        counts[case["set"]] += 1
        if not case["ok"]:
            reasons.append(f"{case['set']} {case['name']}: {case.get('detail', 'mismatch')}")
    for name, expected in crypto_cases_expected().items():
        if counts[name] != expected:
            reasons.append(f"{counts[name]} {name} cases, the vectors have {expected}")
    return not reasons, reasons


# --- P3-R09 security state across reboots ----------------------------------------------------

REBOOT_CRITERIA: dict[str, Any] = {
    "reboots_min": 20,
    "decode_failures": 0,
    "counters": "no (src, counter) heard twice, and every counter after a reboot is above every "
    "counter before it",
    "replays": "a downlink captured before each reboot and replayed after it is rejected as "
    "duplicate or stale and never acted on",
}
REPLAY_REJECTIONS = frozenset({"duplicate", "stale"})


def reused_counters(uplinks: Iterable[tuple[int, int, bytes]]) -> list[str]:
    """(src, counter) pairs heard with different encrypted bodies: a reused nonce.

    The same packet heard twice, directly and through a relay, differs only in its hop fields
    and is not a reuse, so only the bytes after the header are compared.
    """
    bodies: dict[tuple[int, int], bytes] = {}
    problems: list[str] = []
    for src, counter, raw in uplinks:
        body = raw[k.HEADER_LEN :]
        first = bodies.setdefault((src, counter), body)
        if first != body:
            problems.append(f"tracker {src} sent two packets with counter {counter}")
    return problems


def counter_problems(uplinks: Sequence[Sequence[int]]) -> list[str]:
    """Reused counters in `[src, counter, boot]` triples of distinct packets, in arrival order."""
    problems: list[str] = []
    seen: set[tuple[int, int]] = set()
    highest: dict[tuple[int, int], int] = {}
    for src, counter, boot in uplinks:
        if (src, counter) in seen:
            problems.append(f"tracker {src} reused counter {counter}")
        seen.add((src, counter))
        key = (src, boot)
        highest[key] = max(highest.get(key, counter), counter)
        earlier = [h for (s, b), h in highest.items() if s == src and b < boot]
        if earlier and counter <= max(earlier):
            problems.append(f"tracker {src} counter {counter} after boot {boot} is not new")
    return problems


def evaluate_reboot(m: Measurements) -> Evaluation:
    reasons: list[str] = []
    if m.get("reboots", 0) < REBOOT_CRITERIA["reboots_min"]:
        reasons.append(f"{m.get('reboots', 0)} reboots, need {REBOOT_CRITERIA['reboots_min']}")
    if m.get("decode_failures", 0):
        reasons.append(f"{m['decode_failures']} packets the reference decoder rejected")
    reasons += counter_problems(m.get("uplinks", []))
    replays = m.get("replays", [])
    if len(replays) < REBOOT_CRITERIA["reboots_min"]:
        reasons.append(f"{len(replays)} replays, need one per reboot")
    for r in replays:
        if r.get("result") not in REPLAY_REJECTIONS or r.get("acted"):
            reasons.append(f"replay after reboot {r.get('reboot')}: {r.get('result')}")
    if not any(b > 0 for _, _, b in m.get("uplinks", [])):
        reasons.append("no packet was heard after a reboot")
    return not reasons, reasons


# --- P3-R10 the evaluation log copied over USB -----------------------------------------------

LOG_CRITERIA: dict[str, Any] = {
    "loads": "every file copied with `log dump` loads with fireteam_link.analysis.tracker_log",
    "kinds_min": ["boot", "tx", "fix", "bat"],
}


def evaluate_log(m: Measurements) -> Evaluation:
    reasons = [f"load error: {e}" for e in m.get("errors", [])]
    if m.get("lines", 0) == 0:
        reasons.append("the log is empty")
    missing = [kind for kind in LOG_CRITERIA["kinds_min"] if not m.get("kinds", {}).get(kind)]
    if missing:
        reasons.append(f"no {', '.join(missing)} lines")
    return not reasons, reasons


# --- P3-G1 the one-hour gate -----------------------------------------------------------------

GATE_SCENARIOS = ("sos", "man_down_cancel", "man_down_expiry", "commands", "relay_only", "replay")
GATE_CRITERIA: dict[str, Any] = {
    "duration_s_min": 3600,
    "trackers_min": 3,
    "decode_failures": 0,
    "counter_reuse": 0,
    "status_mismatches": "0: every STATUS the Pi decoded matches a transmission in the tracker's "
    "own log",
    "cadence": {
        "bounds_s": {m: list(b) for m, b in CADENCE_BOUNDS.items()},
        "inside_min": CADENCE_INSIDE_MIN,
        "still_samples_min": CADENCE_SAMPLES_MIN,
    },
    "scenarios": list(GATE_SCENARIOS),
    "replay_reactions": 0,
}


def evaluate_gate(m: Measurements) -> Evaluation:
    reasons: list[str] = []
    if m.get("duration_s", 0) < GATE_CRITERIA["duration_s_min"]:
        reasons.append(
            f"ran {m.get('duration_s', 0):.0f} s, need {GATE_CRITERIA['duration_s_min']}"
        )
    trackers = m.get("trackers", [])
    if len(trackers) < GATE_CRITERIA["trackers_min"]:
        reasons.append(f"{len(trackers)} trackers, need {GATE_CRITERIA['trackers_min']}")
    for key in ("decode_failures", "counter_reuse", "status_mismatches"):
        if m.get(key, 0):
            reasons.append(f"{key}: {m[key]}")
    reasons += [f"log: {e}" for e in m.get("log_errors", [])]
    for dev_id, intervals in m.get("cadence", {}).items():
        ok, why = evaluate_cadence(intervals)
        reasons += [f"tracker {dev_id} cadence: {w}" for w in why] if not ok else []
    if len(m.get("cadence", {})) < len(trackers):
        reasons.append("cadence is missing for some trackers")
    results = {s["name"]: s for s in m.get("scenarios", [])}
    for name in GATE_SCENARIOS:
        scenario = results.get(name)
        if scenario is None:
            reasons.append(f"scenario {name} did not run")
        elif not scenario["passed"]:
            reasons.append(f"scenario {name}: {scenario.get('detail', 'failed')}")
    if m.get("replay_reactions", 0):
        reasons.append(f"{m['replay_reactions']} reactions to replayed packets")
    return not reasons, reasons


CHECKS: dict[str, CheckSpec] = {
    "crypto_vectors": CheckSpec(
        "P3-R01",
        "Crypto and nonce vectors on the AES peripheral",
        CRYPTO_CRITERIA,
        evaluate_crypto,
        phase=3,
    ),
    "reboot_persistence": CheckSpec(
        "P3-R09", "20 reboots during live traffic", REBOOT_CRITERIA, evaluate_reboot, phase=3
    ),
    "tracker_log": CheckSpec(
        "P3-R10", "Evaluation log copied over USB", LOG_CRITERIA, evaluate_log, phase=3
    ),
    "phase3_gate": CheckSpec(
        "P3-G1",
        "One-hour run of three trackers and the gateway",
        GATE_CRITERIA,
        evaluate_gate,
        phase=3,
    ),
}
