"""Phase 3 bench tooling: criteria, the command post's air side, and the session (decision 0042).

The bench checks themselves need hardware; these tests hold the code that judges them to the
committed vectors and to the sample log the tracker core writes, so a check cannot pass or fail
for a reason that has nothing to do with the boards.
"""

from __future__ import annotations

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from fireteam_link.analysis.tracker_log import load_file, parse_line
from fireteam_link.bench import criteria, phase3, verify
from fireteam_link.bench.air import CommandPost, load_keystore
from fireteam_link.bench.link import GatewayLink, TrackerConsole
from fireteam_link.bench.results import build_result, result_path, results_dir, write_result
from fireteam_link.bench.session import Session, Tracker
from fireteam_link.protocol.constants import Direction, MsgType
from fireteam_link.protocol.crypto import build_nonce, open_packet
from fireteam_link.protocol.framing import RadioRx
from fireteam_link.protocol.packet import (
    EventAckBody,
    Malformed,
    decode_packet,
    decrypt_body,
    parse_header,
)

REPO = Path(__file__).resolve().parents[3]
SAMPLE = REPO / "protocol/test-vectors/tracker-log-sample.csv"
PACKETS = json.loads((REPO / "protocol/test-vectors/packets.json").read_text())
VECTOR = {v["name"]: v for v in PACKETS["positive"]}

pytestmark = [pytest.mark.phase3, pytest.mark.decision("0042")]


# --- A board answering like firmware/common/test_apps/crypto_vectors, from the reference -----


def fake_board(command: str, kind: str) -> Mapping[str, Any]:
    name, *args = command.split()
    if name == "seal":
        key, nonce, aad, plaintext = (bytes.fromhex(a) for a in args)
        return {"t": "seal", "out": AESGCM(key).encrypt(nonce, plaintext, aad).hex()}
    if name == "open":
        net_id, key, packet = int(args[0]), bytes.fromhex(args[1]), bytes.fromhex(args[2])
        try:
            header = parse_header(packet, None if net_id < 0 else net_id)
            plaintext = decrypt_body(header, packet, key)
        except Malformed as exc:
            return {"t": "open", "result": exc.reason, "plaintext": ""}
        return {"t": "open", "result": "ok", "plaintext": plaintext.hex()}
    if name == "tag":
        direction = Direction(int(args[0]))
        key, packet = bytes.fromhex(args[1]), bytes.fromhex(args[2])
        try:
            open_packet(key, direction, packet)
        except InvalidTag:
            return {"t": "tag", "result": "auth_failed"}
        return {"t": "tag", "result": "ok"}
    if name == "nonce":
        d, net, src, dst, counter = (int(a) for a in args)
        return {"t": "nonce", "nonce": build_nonce(Direction(d), net, src, dst, counter).hex()}
    raise AssertionError(command)


@pytest.mark.req("P3-R01")
@pytest.mark.decision("0035")
def test_every_vector_is_sent_and_judged() -> None:
    cases = phase3.run_crypto_vectors(fake_board)
    assert all(c["ok"] for c in cases), [c for c in cases if not c["ok"]]
    measurements = {"hw_aes": 1, "hw_gcm": 1, "cases": cases}
    assert phase3.evaluate_crypto(measurements) == (True, [])
    counts = phase3.crypto_cases_expected()
    assert sum(counts.values()) == len(cases)
    assert counts["negative"] > 0


@pytest.mark.req("P3-R01")
@pytest.mark.decision("0035")
def test_a_wrong_answer_or_the_software_path_fails_the_crypto_check() -> None:
    def corrupt(command: str, kind: str) -> Mapping[str, Any]:
        answer = dict(fake_board(command, kind))
        if kind == "seal" and command.split()[1] == VECTOR["sos_typical"]["key_hex"]:
            answer["out"] = "00" + answer["out"][2:]
        return answer

    passed, reasons = phase3.evaluate_crypto(
        {"hw_aes": 1, "hw_gcm": 1, "cases": phase3.run_crypto_vectors(corrupt)}
    )
    assert not passed
    assert any("seal sos_typical" in r for r in reasons)
    good = phase3.run_crypto_vectors(fake_board)
    assert not phase3.evaluate_crypto({"hw_aes": 1, "hw_gcm": 0, "cases": good})[0]
    assert not phase3.evaluate_crypto({"hw_aes": 1, "hw_gcm": 1, "cases": good[1:]})[0]


# --- Cadence from tracker logs ---------------------------------------------------------------


@pytest.mark.req("P3-R03")
@pytest.mark.decision("0041")
def test_status_intervals_from_the_sample_log_fall_inside_the_decided_bounds() -> None:
    intervals = phase3.status_intervals(load_file(SAMPLE))
    assert intervals["still"]
    assert intervals["moving"]
    for mode, values in intervals.items():
        low, high = phase3.CADENCE_BOUNDS[mode]
        assert all(low <= v <= high for v in values), (mode, values)


def lines(*rows: str) -> list[Any]:
    return [parse_line(f"0000000a,{row}") for row in rows]


@pytest.mark.req("P3-R03")
def test_state_changes_and_reboots_split_the_intervals() -> None:
    records = lines(
        "0,0,0,boot,poweron,0.3.0,2,1,1,1",
        "1000,0,0,tx,STATUS,1,0,0,30,ok",
        "61000,0,0,tx,STATUS,2,0,0,30,busy",  # a skipped attempt keeps the schedule: counted
        "62000,0,0,state,S1,sos,SOS_IDLE,SOS_ACTIVE",
        "62300,0,0,tx,STATUS,3,0,0,30,ok",  # a state-change report: not counted
        "70000,0,0,motion,1",
        "70200,0,0,tx,STATUS,4,0,0,30,ok",
        "80100,0,0,tx,STATUS,5,0,0,30,ok",
        "90000,0,0,bat,3500,0",
        "90100,0,0,tx,STATUS,6,0,0,30,ok",
        "95000,0,0,bat,3400,1",  # the low-battery flag changed
        "95300,0,0,tx,STATUS,7,0,0,30,ok",
    )
    reboot = [parse_line("0000000b,500,0,0,tx,STATUS,8,0,0,30,ok")]
    assert phase3.status_intervals(records + reboot) == {"still": [60.0], "moving": [9.9, 10.0]}


@pytest.mark.req("P3-R03")
def test_cadence_needs_enough_samples_inside_the_bounds_and_real_jitter() -> None:
    varied = [54.5 + (i * 7 % 11) for i in range(30)]
    assert phase3.evaluate_cadence({"still": varied, "moving": [9.5, 10.4]}) == (True, [])
    assert not phase3.evaluate_cadence({"still": varied[:5]})[0]
    assert not phase3.evaluate_cadence({"still": [*varied, 70.0]})[0]
    assert not phase3.evaluate_cadence({"still": [60.0] * 30})[0]
    assert not phase3.evaluate_cadence({"still": varied, "moving": [12.0]})[0]


# --- Counters across reboots and relays ------------------------------------------------------


@pytest.mark.req("P3-R09")
@pytest.mark.decision("0037")
def test_a_relayed_copy_is_not_a_reused_counter_but_a_new_body_is() -> None:
    v = VECTOR["status_moving_valid_fix"]
    raw = bytes.fromhex(v["packet_hex"])
    relayed = bytes.fromhex(PACKETS["relay_metadata"][0]["packet_hex"])
    other = bytes.fromhex(VECTOR["status_imu_fault_unknown_hdop"]["packet_hex"])
    assert phase3.reused_counters([(2, 4096, raw), (2, 4096, relayed)]) == []
    assert phase3.reused_counters([(2, 4096, raw), (2, 4096, other)]) != []


REBOOT_PASSING: dict[str, Any] = {
    "reboots": 20,
    "uplinks": [[2, 10 * boot + i, boot] for boot in range(21) for i in range(3)],
    "decode_failures": 0,
    "replays": [{"reboot": i, "result": "duplicate", "acted": False} for i in range(1, 21)],
}


@pytest.mark.req("P3-R09")
@pytest.mark.decision("0037")
@pytest.mark.parametrize(
    ("change", "why"),
    [
        (lambda m: m.update(reboots=19), "reboots"),
        (lambda m: m.update(decode_failures=1), "decoder"),
        (lambda m: m["uplinks"].append([2, 5, 20]), "not new"),
        (lambda m: m["uplinks"].append([2, 300, 20]), None),
        (lambda m: m["uplinks"].append(list(m["uplinks"][0])), "reused"),
        (lambda m: m["replays"][3].update(result="accepted"), "replay after reboot 4"),
        (lambda m: m["replays"][3].update(acted=True), "replay after reboot 4"),
        (lambda m: m["replays"].pop(), "replays"),
    ],
)
def test_reboot_criteria(change: Any, why: str | None) -> None:
    assert phase3.evaluate_reboot(REBOOT_PASSING) == (True, [])
    m = copy.deepcopy(REBOOT_PASSING)
    change(m)
    passed, reasons = phase3.evaluate_reboot(m)
    if why is None:
        assert passed, reasons
    else:
        assert not passed
        assert any(why in r for r in reasons), reasons


# --- Log, gate, and result files --------------------------------------------------------------


@pytest.mark.req("P3-R10")
@pytest.mark.decision("0041")
def test_log_criteria() -> None:
    kinds = {"boot": 1, "tx": 9, "fix": 4, "bat": 2}
    assert phase3.evaluate_log({"files": 1, "lines": 16, "kinds": kinds, "errors": []})[0]
    assert not phase3.evaluate_log({"files": 1, "lines": 0, "kinds": {}, "errors": []})[0]
    assert not phase3.evaluate_log({"lines": 16, "kinds": kinds, "errors": ["x.CSV:3: bad"]})[0]
    assert not phase3.evaluate_log({"lines": 16, "kinds": {"boot": 1}, "errors": []})[0]


GATE_PASSING: dict[str, Any] = {
    "duration_s": 3605.0,
    "trackers": [2, 3, 4],
    "relay_only": 4,
    "decode_failures": 0,
    "counter_reuse": 0,
    "status_mismatches": 0,
    "cadence": {
        str(d): {"still": [55.0 + (i * 3 % 10) for i in range(40)], "moving": []} for d in (2, 3, 4)
    },
    "scenarios": [{"name": n, "passed": True} for n in phase3.GATE_SCENARIOS],
    "replay_reactions": 0,
    "log_errors": [],
}


@pytest.mark.req("P3-G1")
@pytest.mark.parametrize(
    "change",
    [
        lambda m: m.update(duration_s=3000),
        lambda m: m.update(trackers=[2, 3]),
        lambda m: m.update(decode_failures=1),
        lambda m: m.update(counter_reuse=1),
        lambda m: m.update(status_mismatches=2),
        lambda m: m.update(log_errors=["tracker 2: bad line"]),
        lambda m: m["cadence"]["3"]["still"].append(80.0),
        lambda m: m["cadence"].pop("4"),
        lambda m: m["scenarios"][2].update(passed=False, detail="no M11"),
        lambda m: m["scenarios"].pop(),
        lambda m: m.update(replay_reactions=1),
    ],
)
def test_each_gate_criterion_fails_on_its_own(change: Any) -> None:
    assert phase3.evaluate_gate(GATE_PASSING) == (True, [])
    m = copy.deepcopy(GATE_PASSING)
    change(m)
    passed, reasons = phase3.evaluate_gate(m)
    assert not passed
    assert reasons


@pytest.mark.req("P3-G2")
def test_the_phase3_smoke_test_uses_the_phase2_criteria() -> None:
    smoke, again = criteria.CHECKS["smoke"], criteria.CHECKS["smoke_phase3"]
    assert (again.requirement, again.phase) == ("P3-G2", 3)
    assert again.criteria == smoke.criteria


@pytest.mark.req("P3-G4")
def test_phase3_results_go_to_their_own_folder(tmp_path: Path) -> None:
    owners = {s.requirement for s in criteria.CHECKS.values() if s.phase == 3}
    assert owners == {"P3-R01", "P3-R09", "P3-R10", "P3-G1", "P3-G2"}
    assert result_path("phase3_gate") == results_dir(3) / "phase3_gate.json"
    assert result_path("smoke") == results_dir(2) / "smoke.json"
    code, message = verify.verify("smoke_phase3", tmp_path)
    assert code == verify.NOT_RUN
    assert "smoke.py --phase3" in message
    result = build_result(
        "tracker_log",
        boards={"tracker": "V2"},
        measurements={"files": 1, "lines": 5, "kinds": {"boot": 1, "tx": 1, "fix": 1, "bat": 1}},
        operator="bench",
    )
    assert result["phase"] == 3
    write_result(result, tmp_path)
    assert verify.verify("tracker_log", tmp_path)[0] == 0


# --- The command post's side ------------------------------------------------------------------


def keystore(tmp_path: Path, entries: list[dict[str, Any]]) -> Path:
    path = tmp_path / "keystore.json"
    path.write_text(json.dumps(entries))
    return path


KEY_2 = VECTOR["sos_typical"]["key_hex"]


def test_the_keystore_loads_enabled_trackers_only(tmp_path: Path) -> None:
    path = keystore(
        tmp_path,
        [
            {"dev_id": 2, "label": "T2", "key_ver": 1, "aes_key": KEY_2, "enabled": True},
            {"dev_id": 3, "label": "T3", "key_ver": 1, "aes_key": "00" * 16, "enabled": False},
        ],
    )
    assert load_keystore(path) == {2: bytes.fromhex(KEY_2)}
    bad = keystore(tmp_path, [{"dev_id": 2, "aes_key": "00" * 15, "enabled": True}])
    with pytest.raises(ValueError, match="16 bytes"):
        load_keystore(bad)


@pytest.mark.req("P3-R04")
def test_downlinks_open_with_the_tracker_key_and_counters_rise() -> None:
    post = CommandPost(1, {2: bytes.fromhex(KEY_2)}, downlink_counter=100)
    first = decode_packet(post.event_ack(2, MsgType.SOS, 7), bytes.fromhex(KEY_2), 1)
    second = decode_packet(post.command(2, 5, 1, "HOLD"), bytes.fromhex(KEY_2), 1)
    assert first.body == EventAckBody(7, MsgType.SOS)
    assert (first.header.src, first.header.dst) == (0, 2)
    assert second.header.counter == first.header.counter + 1 == 102


def rx(packet_hex: str) -> RadioRx:
    return RadioRx(-700, 20, 0, 0, bytes.fromhex(packet_hex))


def session(relay_only: int | None = None) -> Session:
    post = CommandPost(1, {2: bytes.fromhex(KEY_2)})
    tracker = Tracker(2, TrackerConsole("loop://"))
    return Session(GatewayLink("loop://"), post, {2: tracker}, relay_only=relay_only)


@pytest.mark.req("P3-R04")
def test_the_session_acknowledges_urgent_events() -> None:
    s = session()
    s._heard(s.post.receive(rx(VECTOR["sos_typical"]["packet_hex"])))
    assert len(s.uplinks) == 1
    assert len(s.sent) == 1
    ack = decode_packet(s.sent[0], bytes.fromhex(KEY_2), 1)
    assert ack.body == EventAckBody(VECTOR["sos_typical"]["body"]["event_id"], MsgType.SOS)


@pytest.mark.req("P3-R08")
def test_relay_only_keeps_relayed_copies_and_discards_direct_ones() -> None:
    s = session(relay_only=2)
    s._heard(s.post.receive(rx(VECTOR["status_moving_valid_fix"]["packet_hex"])))
    s._heard(s.post.receive(rx(VECTOR["status_relayed_once"]["packet_hex"])))
    assert s.dropped_direct == 1
    assert [u.packet.header.hop_count for u in s.uplinks] == [1]


def test_rejects_are_counted_but_echoed_downlinks_and_bench_packets_are_not() -> None:
    s = session()
    s._heard(s.post.receive(rx(VECTOR["command_typical"]["packet_hex"])))  # a relayed downlink
    tampered = bytearray.fromhex(VECTOR["status_moving_valid_fix"]["packet_hex"])
    tampered[-1] ^= 1
    s._heard(s.post.receive(RadioRx(-700, 20, 0, 0, bytes(tampered))))
    assert len(s.decode_failures) == 1
    assert s.decode_failures[0].startswith("auth_failed")


def test_the_session_reads_streamed_log_lines() -> None:
    s = session()
    tracker = s.trackers[2]
    s._record(tracker, {"t": "log", "line": "5eed0001,0,0,0,bat,3990,0"})
    s._record(tracker, {"t": "log", "line": "5eed0001,0,0,0,bat"})
    s._record(tracker, {"t": "ok", "cmd": "btn"})
    assert [r.kind for r in tracker.log] == ["bat"]
    assert len(tracker.log_errors) == 1
    assert tracker.records == [{"t": "ok", "cmd": "btn"}]
