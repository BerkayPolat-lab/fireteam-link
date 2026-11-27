"""Phase 2 bench tooling: packets, records, criteria, and result verification (decision 0031)."""

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bench import criteria, verify
from fireteam_link.bench.packets import BenchPacket, BenchPacketError
from fireteam_link.bench.records import parse_record, parse_records
from fireteam_link.bench.results import build_result, load_result, write_result
from fireteam_link.protocol.airtime import time_on_air_ms

REPO = Path(__file__).resolve().parents[3]
C_TEST = REPO / "firmware/common/test/p2_bench_packet.c"

pytestmark = [pytest.mark.phase2, pytest.mark.decision("0031")]


def c_example_hex() -> str:
    """The packet the C host test encodes, so both implementations are held to one value."""
    match = re.search(r"((?:\s*\"[0-9a-f]+\"\s*\\?\n?)+)", C_TEST.read_text())
    assert match is not None
    return "".join(re.findall(r"\"([0-9a-f]+)\"", match.group(1)))


EXAMPLE = BenchPacket(
    sender=7,
    kind=1,
    seq=1000,
    uptime_ms=100_000,
    battery_mv=4048,
    flags=0x21,
    sats=8,
    lat_e7=475_459_116,
    lon_e7=-114_299_326,
)


@pytest.mark.req("P2-R07")
def test_bench_packet_matches_the_c_encoder() -> None:
    data = bytes.fromhex(c_example_hex())
    assert len(data) == 45
    assert BenchPacket.decode(data) == EXAMPLE
    assert EXAMPLE.encode() == data
    assert EXAMPLE.fix_valid


@pytest.mark.req("P2-R07")
@pytest.mark.parametrize(
    "mutate",
    [
        lambda b: b[:-1],
        lambda b: b"XLB2" + b[4:],
        lambda b: b[:-1] + b"\x01",
    ],
    ids=["short", "magic", "padding"],
)
def test_bench_packet_rejects_corruption(mutate: Any) -> None:
    with pytest.raises(BenchPacketError):
        BenchPacket.decode(mutate(EXAMPLE.encode()))


def test_records_are_found_in_console_noise() -> None:
    lines = [
        "I (1234) tracker: bring-up firmware running",
        'fl> @{"t":"imu","ok":1,"az":1002}',
        "@{not json}",
        '@{"no_type":1}',
        '@{"t":"bat","mv":3987}\r',
    ]
    assert [r["t"] for r in parse_records(lines)] == ["imu", "bat"]
    assert parse_record("plain text") is None


@pytest.mark.req("P2-R07")
@pytest.mark.decision("0028")
def test_sync_word_registers_for_fl1() -> None:
    assert criteria.sync_word_registers(0x12) == [0x14, 0x24]
    assert criteria.sync_word_registers(0x34) == [0x34, 0x44]


def test_distance_m() -> None:
    assert criteria.distance_m(47.0, -122.0, 47.0, -122.0) == 0
    # 0.0001 degree of latitude is about 11.1 m.
    assert criteria.distance_m(47.0, -122.0, 47.0001, -122.0) == pytest.approx(11.12, abs=0.05)


def dump(length: int = 45) -> dict[str, Any]:
    return {
        **criteria.DECIDED_RADIO,
        "sync_regs": [0x14, 0x24],
        "last_tx_len": length,
        "measured_airtime_ms": round(time_on_air_ms(length)),
    }


def health(board: str, minutes: int, **override: Any) -> list[dict[str, Any]]:
    base = {"t": "health", "heap_free": 200_000, "heap_min": 190_000}
    base.update(dict.fromkeys(criteria.ERROR_COUNTERS[board], 0))
    if board == "tracker":
        base["imu_fault"] = 0
    records = [{**base, "uptime_ms": 5000 + i * 10_000} for i in range(minutes * 6 + 1)]
    records[-1].update(override)
    return records


def stability(minutes: int) -> dict[str, Any]:
    return {
        "duration_s": minutes * 60,
        "boot_records": 0,
        "on_battery": True,
        "health": {"tracker": health("tracker", minutes), "gateway": health("gateway", minutes)},
        "packets": {"expected": minutes * 6, "received_at_pi": minutes * 6},
    }


# A passing measurement set for every check; each failure case below breaks exactly one rule.
PASSING: dict[str, dict[str, Any]] = {
    "gnss": {
        "cold_starts_s": [28, 31, 30, 35, 29],
        "ttff_bound_s": 60,
        "outdoor": {
            "lat_e7": 475_459_116,
            "lon_e7": -1_222_993_260,
            "reference_lat": 47.5459150,
            "reference_lon": -122.2993200,
        },
        "indoor": {"records": 120, "fix_records": 0},
    },
    "imu": {
        "rest": {"accel_mg": [12, -8, 1003], "gyro_mdps": [150, -320, 90]},
        "orientations": [
            {"label": "+x", "accel_mg": [998, 10, 30]},
            {"label": "-x", "accel_mg": [-1001, 5, -20]},
            {"label": "+y", "accel_mg": [3, 995, 12]},
            {"label": "-y", "accel_mg": [8, -1004, 40]},
            {"label": "+z", "accel_mg": [12, -8, 1003]},
            {"label": "-z", "accel_mg": [-15, 2, -998]},
        ],
        "disconnect": {"failed_read_max_us": 5400, "fault_after_reads": 25},
    },
    "lipo": {
        "polarity_ok": True,
        "connector": "fits",
        "charge_current_ma_max": 480,
        "pack_rated_charge_ma": 1000,
        "charged_full": True,
        "boot_on_battery": True,
        "packet_received_on_battery": True,
    },
    "battery": {
        "points": [
            {"source": "supply", "meter_mv": 3400, "reported_mv": 3420},
            {"source": "supply", "meter_mv": 3800, "reported_mv": 3785},
            {"source": "supply", "meter_mv": 4200, "reported_mv": 4231},
            {"source": "pack", "meter_mv": 4105, "reported_mv": 4090},
        ]
    },
    "battery_life": {
        "trackers": [
            {"id": "T1", "last_packet_uptime_ms": 13 * 3_600_000},
            {"id": "T2", "last_packet_uptime_ms": int(12.5 * 3_600_000)},
        ],
        "average_current": {"ma": 92.0, "minutes": 10},
    },
    "inputs": {
        "presses": {"sos": {"pressed": 20, "events": 20}, "user": {"pressed": 20, "events": 20}},
        "buzzer": [{"played": p, "identified": p} for p in criteria.BUZZER_PATTERNS],
    },
    "radio_p2p": {
        "directions": {
            "tracker_to_gateway": {
                "sent": 100,
                "received": 100,
                "rssi_dbm": [-40.0] * 100,
                "snr_db": [9.5] * 100,
            },
            "gateway_to_tracker": {
                "sent": 100,
                "received": 99,
                "rssi_dbm": [-42.0] * 99,
                "snr_db": [9.0] * 99,
            },
        },
        "dumps": {"tracker": dump(), "gateway": dump()},
        "conducted_power_dbm": {"tracker": 20.4, "gateway": 19.6},
        "power_tolerance_db": 1.0,
    },
    "gateway_loopback": {
        "sent": 1000,
        "echoed": 1000,
        "mismatched": 0,
        "max_length_sent": 125,
        "replug": {
            "frames_after_replug": 20,
            "boot_id_before": 0x1234,
            "boot_id_after": 0x1234,
            "serial_errors_before": 0,
            "serial_errors_after": 6,
        },
    },
    "wiring_rebuild": {
        "builder_wired_first_tracker": False,
        "document_only": True,
        "smoke_passed": True,
    },
    "full_run": stability(30),
    "smoke": stability(5),
}


def broken(check: str, path: str, value: Any) -> dict[str, Any]:
    m = copy.deepcopy(PASSING[check])
    *parents, leaf = path.split(".")
    target: Any = m
    for p in parents:
        target = target[int(p)] if p.isdigit() else target[p]
    target[int(leaf) if leaf.isdigit() else leaf] = value
    return m


FAILING = [
    ("gnss", "cold_starts_s", [28, 31, 30, 35]),
    ("gnss", "ttff_bound_s", 130),
    ("gnss", "cold_starts_s", [28, 31, 30, 35, 61]),
    ("gnss", "outdoor.reference_lat", 47.5461),
    ("gnss", "indoor.fix_records", 1),
    ("imu", "rest.accel_mg", [0, 0, 1150]),
    ("imu", "rest.gyro_mdps", [150, 5000, 90]),
    ("imu", "orientations.0.accel_mg", [-998, 10, 30]),
    ("imu", "orientations", []),
    ("imu", "disconnect.failed_read_max_us", 1_000_000),
    ("imu", "disconnect.fault_after_reads", 24),
    ("lipo", "polarity_ok", False),
    ("lipo", "connector", "adapter"),
    ("lipo", "charge_current_ma_max", 1200),
    ("lipo", "packet_received_on_battery", False),
    ("battery", "points.1.reported_mv", 3860),
    ("battery", "points.3.source", "supply"),
    ("battery_life", "trackers.1.last_packet_uptime_ms", 11 * 3_600_000),
    ("battery_life", "average_current.minutes", 5),
    ("inputs", "presses.sos.events", 21),
    ("inputs", "buzzer.2.identified", "sos"),
    ("radio_p2p", "directions.gateway_to_tracker.received", 98),
    ("radio_p2p", "directions.tracker_to_gateway.snr_db", []),
    ("radio_p2p", "dumps.gateway.spreading_factor", 10),
    ("radio_p2p", "dumps.tracker.sync_regs", [0x34, 0x44]),
    ("radio_p2p", "dumps.tracker.measured_airtime_ms", 120),
    ("radio_p2p", "conducted_power_dbm.gateway", 27.5),
    ("gateway_loopback", "echoed", 999),
    ("gateway_loopback", "max_length_sent", 0),
    ("gateway_loopback", "replug.boot_id_after", 0x9999),
    ("gateway_loopback", "replug.serial_errors_after", 0),
    ("wiring_rebuild", "builder_wired_first_tracker", True),
    ("full_run", "duration_s", 1700),
    ("full_run", "boot_records", 1),
    ("full_run", "on_battery", False),
    ("full_run", "packets.received_at_pi", 170),
    ("smoke", "health.tracker", health("tracker", 5, i2c_err=3)),
    ("smoke", "health.gateway", health("gateway", 5, heap_free=150_000)),
    ("smoke", "health.tracker", health("tracker", 5, uptime_ms=1000)),
    ("smoke", "health.tracker", health("tracker", 5, imu_fault=1)),
]


# The Phase 3 checks have their own tests in test_phase3.py.
PHASE2_CHECKS = sorted(name for name, spec in criteria.CHECKS.items() if spec.phase == 2)

# The decision record each check's criteria come from.
DECISION_OF = {
    "gnss": "0023",
    "imu": "0024",
    "lipo": "0026",
    "battery": "0025",
    "battery_life": "0026",
    "inputs": "0027",
    "radio_p2p": "0028",
    "gateway_loopback": "0029",
    "wiring_rebuild": "0021",
    "full_run": "0030",
    "smoke": "0030",
}


def marked(check: str, *values: Any) -> Any:
    """A parameter carrying its check's requirement and decision markers."""
    spec = criteria.CHECKS[check]
    marks = [pytest.mark.req(spec.requirement), pytest.mark.decision(DECISION_OF[check])]
    return pytest.param(check, *values, marks=marks)


@pytest.mark.parametrize("check", [marked(c) for c in PHASE2_CHECKS])
def test_passing_measurements_pass(check: str) -> None:
    passed, reasons = criteria.CHECKS[check].evaluate(PASSING[check])
    assert passed, reasons


@pytest.mark.parametrize(("check", "path", "value"), [marked(*case) for case in FAILING])
def test_each_criterion_fails_on_its_own(check: str, path: str, value: Any) -> None:
    passed, reasons = criteria.CHECKS[check].evaluate(broken(check, path, value))
    assert not passed
    assert reasons


def test_every_requirement_and_gate_has_a_check() -> None:
    assert set(DECISION_OF) == set(PHASE2_CHECKS)
    owners = {criteria.CHECKS[c].requirement for c in PHASE2_CHECKS}
    assert owners == {f"P2-R0{i}" for i in range(1, 10)} | {"P2-G1", "P2-G2"}


@pytest.mark.req("P2-G6")
def test_verify_recomputes_recorded_verdicts(tmp_path: Path) -> None:
    assert verify.verify("imu", tmp_path)[0] == verify.NOT_RUN

    result = build_result(
        "imu", boards={"tracker": "V2"}, measurements=PASSING["imu"], operator="bench"
    )
    assert result["verdict"] == "pass"
    write_result(result, tmp_path)
    assert load_result("imu", tmp_path) == result
    assert verify.verify("imu", tmp_path)[0] == 0
    assert verify.main(["imu", "--dir", str(tmp_path)]) == 0
    assert verify.main(["imu", "gnss", "--dir", str(tmp_path)]) == verify.NOT_RUN

    # A hand-edited verdict that the raw data does not support is caught.
    path = tmp_path / "imu.json"
    tampered = json.loads(path.read_text())
    tampered["measurements"]["disconnect"]["fault_after_reads"] = 30
    path.write_text(json.dumps(tampered))
    code, message = verify.verify("imu", tmp_path)
    assert code == 1
    assert "recorded pass" in message

    # A failing run recorded honestly still fails the check.
    failing = build_result(
        "imu",
        boards={"tracker": "V2"},
        measurements=broken("imu", "disconnect.fault_after_reads", 30),
        operator="bench",
    )
    assert failing["verdict"] == "fail"
    write_result(failing, tmp_path)
    assert verify.verify("imu", tmp_path)[0] == 1


@pytest.mark.req("P2-R05")
@pytest.mark.decision("0026")
def test_battery_life_criteria_follow_the_plan() -> None:
    assert criteria.BATTERY_LIFE_CRITERIA == {
        "trackers_min": 2,
        "runtime_min_h": 12,
        "current_measurement_min_minutes": 10,
    }


@pytest.mark.req("P2-G1")
@pytest.mark.req("P2-G2")
@pytest.mark.decision("0030")
def test_stability_runs_share_the_health_criteria() -> None:
    full = criteria.CHECKS["full_run"].criteria
    smoke = criteria.CHECKS["smoke"].criteria
    assert full["duration_min"] == 30
    assert smoke["duration_min"] == 5
    assert {k: v for k, v in full.items() if k != "duration_min"} == {
        k: v for k, v in smoke.items() if k != "duration_min"
    }
    assert criteria.health_reasons("gateway", health("gateway", 2)) == []
    assert criteria.health_reasons("tracker", health("tracker", 0)) == [
        "tracker: fewer than two health records"
    ]
