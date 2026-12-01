"""Pass criteria for every bench check, applied to the raw measurements in a result file.

The Phase 2 checks are here and the Phase 3 checks in phase3.py.

Each criterion quotes its milestone in docs/plan.md or its decision record. The same functions
judge a run when the bench script writes the result and again when the test report re-checks it.
"""

from __future__ import annotations

import itertools
import math
import statistics
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from fireteam_link.bench import phase3
from fireteam_link.bench.spec import CheckSpec, Evaluation, Measurements
from fireteam_link.protocol import constants as k
from fireteam_link.protocol.airtime import time_on_air_ms

BUZZER_PATTERNS = ("sos", "message", "countdown", "error")
# Health counters that must not move during a stability run (decision 0030). Radio CRC failures
# are left out: they come from interference on the air, not from a fault on the board.
ERROR_COUNTERS = {
    "tracker": ("i2c_err", "gnss_err", "adc_err", "radio_err"),
    "gateway": ("serial_err", "radio_err"),
}
# The decided FL1 settings the configuration dumps are compared with (decision 0004).
DECIDED_RADIO: dict[str, Any] = {
    "frequency_hz": k.RADIO_FREQUENCY_HZ,
    "bandwidth_hz": k.RADIO_BANDWIDTH_HZ,
    "spreading_factor": k.RADIO_SPREADING_FACTOR,
    "coding_rate_denominator": k.RADIO_CODING_RATE_DENOMINATOR,
    "preamble_symbols": k.RADIO_PREAMBLE_SYMBOLS,
    "sync_word": k.RADIO_SYNC_WORD,
    "explicit_header": k.RADIO_EXPLICIT_HEADER,
    "phy_crc": k.RADIO_PHY_CRC,
    "low_data_rate_optimize": k.RADIO_LOW_DATA_RATE_OPTIMIZE,
}
HEAP_BAND_BYTES = 8192
WARM_UP_MS = 60_000


def _ratio(part: int, whole: int) -> float:
    return part / whole if whole else 0.0


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres (haversine, mean Earth radius)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * 6_371_008.8 * math.asin(math.sqrt(a))


def sync_word_registers(sync_word: int) -> list[int]:
    """SX126x LoRa sync word registers 0x0740 and 0x0741 for a one-byte sync word.

    Each nibble goes in the high nibble of one register, with 0x4 in the low nibble
    (SX1261/2 data sheet, section 13.4.4; 0x12 gives 0x1424).
    """
    return [((sync_word >> 4) << 4) | 0x4, ((sync_word & 0x0F) << 4) | 0x4]


# --- P2-R01 GNSS ---------------------------------------------------------------------------

GNSS_CRITERIA: dict[str, Any] = {
    "cold_starts": 5,
    "ttff_bound_rule": "twice the median of the cold starts, at most 120 s",
    "ttff_bound_max_s": 120,
    "position_error_max_m": 10,
    "indoor_fix_records_max": 0,
}


def evaluate_gnss(m: Measurements) -> Evaluation:
    c = GNSS_CRITERIA
    reasons: list[str] = []
    starts: list[float] = list(m["cold_starts_s"])
    if len(starts) < c["cold_starts"]:
        reasons.append(f"{len(starts)} cold starts recorded, {c['cold_starts']} needed")
    bound = float(m["ttff_bound_s"])
    if starts and abs(bound - 2 * statistics.median(starts)) > 1:
        reasons.append(f"bound {bound} s is not twice the median {statistics.median(starts)} s")
    if bound > c["ttff_bound_max_s"]:
        reasons.append(f"bound {bound} s exceeds {c['ttff_bound_max_s']} s")
    reasons += [f"cold start {i + 1} took {s} s" for i, s in enumerate(starts) if s > bound]
    out = m["outdoor"]
    error = distance_m(
        out["lat_e7"] / 1e7, out["lon_e7"] / 1e7, out["reference_lat"], out["reference_lon"]
    )
    if error > c["position_error_max_m"]:
        reasons.append(f"position is {error:.1f} m from the phone reference")
    indoor = m["indoor"]
    if indoor["records"] < 1:
        reasons.append("no indoor records")
    if indoor["fix_records"] > c["indoor_fix_records_max"]:
        reasons.append(f"{indoor['fix_records']} indoor records reported a fix")
    return not reasons, reasons


# --- P2-R02 IMU ----------------------------------------------------------------------------

IMU_CRITERIA: dict[str, Any] = {
    "rest_magnitude_mg": [900, 1100],
    "rest_rotation_max_mdps": 3000,
    "orientation_axis_min_mg": 900,
    "orientations": ["+x", "-x", "+y", "-y", "+z", "-z"],
    "failed_read_max_us": 20_000,
    "fault_after_reads": 25,
}


def evaluate_imu(m: Measurements) -> Evaluation:
    c = IMU_CRITERIA
    reasons: list[str] = []
    rest = m["rest"]
    lo, hi = c["rest_magnitude_mg"]
    mag = math.sqrt(sum(a * a for a in rest["accel_mg"]))
    if not lo <= mag <= hi:
        reasons.append(f"magnitude at rest is {mag:.0f} mg")
    for axis, g in zip("xyz", rest["gyro_mdps"], strict=True):
        if abs(g) > c["rest_rotation_max_mdps"]:
            reasons.append(f"rotation at rest on {axis} is {g} mdps")
    seen = set()
    for o in m["orientations"]:
        label = o["label"]
        seen.add(label)
        index = "xyz".index(label[1])
        sign = 1 if label[0] == "+" else -1
        value = o["accel_mg"][index] * sign
        others = [abs(v) for i, v in enumerate(o["accel_mg"]) if i != index]
        if value < c["orientation_axis_min_mg"] or max(others) > value / 2:
            reasons.append(f"{label} up reads {o['accel_mg']}")
    missing = sorted(set(c["orientations"]) - seen)
    if missing:
        reasons.append(f"orientations not recorded: {', '.join(missing)}")
    d = m["disconnect"]
    if d["failed_read_max_us"] > c["failed_read_max_us"]:
        reasons.append(f"a failed read took {d['failed_read_max_us']} us")
    if d["fault_after_reads"] != c["fault_after_reads"]:
        reasons.append(f"IMU_FAULT after {d['fault_after_reads']} reads")
    return not reasons, reasons


# --- P2-R03 LiPo pack ----------------------------------------------------------------------

LIPO_CRITERIA: dict[str, Any] = {
    "polarity_checked_before_connection": True,
    "connector": "fits, or a short adapter with polarity checked again",
    "charge_current": "at most the pack's rated charge current",
    "charged_full_from_tracker_usb": True,
    "boots_and_transmits_on_battery": True,
}


def evaluate_lipo(m: Measurements) -> Evaluation:
    reasons: list[str] = []
    if not m["polarity_ok"]:
        reasons.append("polarity did not match or was not checked")
    if m["connector"] not in ("fits", "adapter"):
        reasons.append(f"connector: {m['connector']}")
    if m["connector"] == "adapter" and not m.get("adapter_polarity_ok", False):
        reasons.append("adapter polarity not checked")
    if m["charge_current_ma_max"] > m["pack_rated_charge_ma"]:
        reasons.append(
            f"charge current {m['charge_current_ma_max']} mA exceeds the rating"
            f" {m['pack_rated_charge_ma']} mA"
        )
    if not m["charged_full"]:
        reasons.append("pack did not charge to full")
    if not (m["boot_on_battery"] and m["packet_received_on_battery"]):
        reasons.append("tracker did not boot and transmit on battery alone")
    return not reasons, reasons


# --- P2-R04 Battery level ------------------------------------------------------------------

BATTERY_CRITERIA: dict[str, Any] = {
    "max_error_mv": 50,
    "supply_voltages_min": 3,
    "pack_readings_min": 1,
}


def evaluate_battery(m: Measurements) -> Evaluation:
    c = BATTERY_CRITERIA
    reasons: list[str] = []
    points = m["points"]
    supplies = {p["meter_mv"] for p in points if p["source"] == "supply"}
    packs = [p for p in points if p["source"] == "pack"]
    if len(supplies) < c["supply_voltages_min"]:
        reasons.append(f"{len(supplies)} supply voltages, {c['supply_voltages_min']} needed")
    if len(packs) < c["pack_readings_min"]:
        reasons.append("no reading on the LiPo pack")
    for p in points:
        error = p["reported_mv"] - p["meter_mv"]
        if abs(error) > c["max_error_mv"]:
            reasons.append(f"{p['source']} at {p['meter_mv']} mV read {p['reported_mv']} mV")
    return not reasons, reasons


# --- P2-R05 Battery life -------------------------------------------------------------------

BATTERY_LIFE_CRITERIA: dict[str, Any] = {
    "trackers_min": 2,
    "runtime_min_h": 12,
    "current_measurement_min_minutes": 10,
}


def evaluate_battery_life(m: Measurements) -> Evaluation:
    c = BATTERY_LIFE_CRITERIA
    reasons: list[str] = []
    trackers = m["trackers"]
    if len(trackers) < c["trackers_min"]:
        reasons.append(f"{len(trackers)} trackers, {c['trackers_min']} needed")
    for t in trackers:
        hours = t["last_packet_uptime_ms"] / 3_600_000
        if hours < c["runtime_min_h"]:
            reasons.append(f"tracker {t['id']} ran {hours:.2f} h")
    current = m["average_current"]
    if current["minutes"] < c["current_measurement_min_minutes"] or current["ma"] <= 0:
        reasons.append("average current not measured for 10 minutes")
    return not reasons, reasons


# --- P2-R06 Inputs and buzzer --------------------------------------------------------------

INPUTS_CRITERIA: dict[str, Any] = {"presses_per_input": 20, "patterns": list(BUZZER_PATTERNS)}


def evaluate_inputs(m: Measurements) -> Evaluation:
    c = INPUTS_CRITERIA
    reasons: list[str] = []
    for name in ("sos", "user"):
        p = m["presses"][name]
        if p["pressed"] != c["presses_per_input"] or p["events"] != p["pressed"]:
            reasons.append(f"{name}: {p['pressed']} presses gave {p['events']} events")
    played = {t["played"] for t in m["buzzer"]}
    missing = sorted(set(c["patterns"]) - played)
    if missing:
        reasons.append(f"patterns not played: {', '.join(missing)}")
    reasons += [
        f"listener heard {t['identified']} when {t['played']} played"
        for t in m["buzzer"]
        if t["identified"] != t["played"]
    ]
    return not reasons, reasons


# --- P2-R07 Point-to-point radio -----------------------------------------------------------

RADIO_CRITERIA: dict[str, Any] = {
    "packets_per_direction_min": 100,
    "delivery_min": 0.99,
    "dump_matches": "constants.json radio section",
    "airtime_tolerance": 0.10,
    "conducted_power_dbm": k.RADIO_TX_POWER_DBM_AT_ANTENNA,
    "power_tolerance_max_db": 2.0,
}


def _dump_reasons(board: str, dump: Mapping[str, Any]) -> list[str]:
    reasons = [
        f"{board} dump {key} is {dump.get(key)!r}, decided {value!r}"
        for key, value in DECIDED_RADIO.items()
        if dump.get(key) != value
    ]
    expected_regs = sync_word_registers(k.RADIO_SYNC_WORD)
    if dump.get("sync_regs") != expected_regs:
        reasons.append(f"{board} sync word registers {dump.get('sync_regs')} != {expected_regs}")
    length = int(dump.get("last_tx_len", 0))
    if length <= 0:
        reasons.append(f"{board} dump has no measured transmission")
    else:
        expected = time_on_air_ms(length)
        measured = float(dump["measured_airtime_ms"])
        if abs(measured - expected) > RADIO_CRITERIA["airtime_tolerance"] * expected:
            reasons.append(
                f"{board} {length}-byte packet took {measured} ms, FL1 gives {expected:.1f} ms"
            )
    return reasons


def evaluate_radio(m: Measurements) -> Evaluation:
    c = RADIO_CRITERIA
    reasons: list[str] = []
    for name, d in m["directions"].items():
        if d["sent"] < c["packets_per_direction_min"]:
            reasons.append(f"{name}: {d['sent']} packets sent")
        if _ratio(d["received"], d["sent"]) < c["delivery_min"]:
            reasons.append(f"{name}: {d['received']}/{d['sent']} received")
        if len(d["rssi_dbm"]) != d["received"] or len(d["snr_db"]) != d["received"]:
            reasons.append(f"{name}: RSSI or SNR not logged for every packet")
    if set(m["directions"]) != {"tracker_to_gateway", "gateway_to_tracker"}:
        reasons.append("both directions are needed")
    for board, dump in m["dumps"].items():
        reasons += _dump_reasons(board, dump)
    if set(m["dumps"]) != {"tracker", "gateway"}:
        reasons.append("a configuration dump from each board is needed")
    tolerance = float(m["power_tolerance_db"])
    if tolerance > c["power_tolerance_max_db"]:
        reasons.append(f"power meter tolerance {tolerance} dB is too coarse")
    for board, dbm in m["conducted_power_dbm"].items():
        if abs(dbm - c["conducted_power_dbm"]) > tolerance:
            reasons.append(f"{board} conducted power {dbm} dBm")
    if set(m["conducted_power_dbm"]) != {"tracker", "gateway"}:
        reasons.append("conducted power is needed on each board")
    return not reasons, reasons


# --- P2-R08 Gateway forwarding -------------------------------------------------------------

LOOPBACK_CRITERIA: dict[str, Any] = {
    "frames_min": 1000,
    "echoed": "every frame, byte for byte",
    "max_length_frames_min": 1,
    "max_packet_len": k.MAX_PACKET_LEN,
    "replug": "forwarding resumes with the same boot_id, and HEARTBEAT counts dropped frames",
}


def evaluate_loopback(m: Measurements) -> Evaluation:
    c = LOOPBACK_CRITERIA
    reasons: list[str] = []
    if m["sent"] < c["frames_min"]:
        reasons.append(f"{m['sent']} frames sent")
    if m["echoed"] != m["sent"] or m["mismatched"]:
        reasons.append(f"{m['echoed']}/{m['sent']} echoed, {m['mismatched']} mismatched")
    if m["max_length_sent"] < c["max_length_frames_min"]:
        reasons.append("no maximum-length frame sent")
    r = m["replug"]
    if not r["frames_after_replug"]:
        reasons.append("no frame forwarded after the replug")
    if r["boot_id_before"] != r["boot_id_after"]:
        reasons.append("the gateway reset during the replug")
    if r["serial_errors_after"] <= r["serial_errors_before"]:
        reasons.append("HEARTBEAT did not count the frames dropped while unplugged")
    return not reasons, reasons


# --- P2-R09 Wiring -------------------------------------------------------------------------

WIRING_CRITERIA: dict[str, Any] = {
    "builder": "a teammate who did not wire the first tracker",
    "from_document_alone": True,
    "works": "the smoke test passes on the rebuilt tracker",
}


def evaluate_wiring(m: Measurements) -> Evaluation:
    reasons: list[str] = []
    if m["builder_wired_first_tracker"]:
        reasons.append("the builder wired the first tracker")
    if not m["document_only"]:
        reasons.append("the builder needed help beyond the document")
    if not m["smoke_passed"]:
        reasons.append("the rebuilt tracker did not pass the smoke test")
    return not reasons, reasons


# --- P2-G1 and P2-G2 stability runs --------------------------------------------------------


def health_reasons(board: str, records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Resets, error counters, and heap stability in a board's health records (decision 0030)."""
    if len(records) < 2:
        return [f"{board}: fewer than two health records"]
    reasons: list[str] = []
    uptimes = [int(r["uptime_ms"]) for r in records]
    if any(b <= a for a, b in itertools.pairwise(uptimes)):
        reasons.append(f"{board}: uptime went backwards, so the board reset")
    first, last = records[0], records[-1]
    for key in ERROR_COUNTERS[board]:
        if key in first and last.get(key) != first[key]:
            reasons.append(f"{board}: {key} rose from {first[key]} to {last.get(key)}")
    if board == "tracker" and any(r.get("imu_fault") for r in records):
        reasons.append("tracker: IMU_FAULT was raised")
    warm = [int(r["heap_free"]) for r in records if int(r["uptime_ms"]) - uptimes[0] >= WARM_UP_MS]
    if warm and max(warm) - min(warm) > HEAP_BAND_BYTES:
        reasons.append(f"{board}: free heap moved {max(warm) - min(warm)} bytes after warm-up")
    return reasons


STABILITY_DELIVERY_MIN = 0.99


def _stability(min_s: int) -> Callable[[Measurements], Evaluation]:
    def evaluate(m: Measurements) -> Evaluation:
        reasons: list[str] = []
        if m["duration_s"] < min_s:
            reasons.append(f"ran {m['duration_s']} s of {min_s} s")
        if m["boot_records"]:
            reasons.append(f"{m['boot_records']} boot records during the run")
        if m["on_battery"] is not True and min_s >= 1800:
            reasons.append("the full-phase run must be on the LiPo pack")
        for board in ("tracker", "gateway"):
            reasons += health_reasons(board, m["health"][board])
        packets = m["packets"]
        if _ratio(packets["received_at_pi"], packets["expected"]) < STABILITY_DELIVERY_MIN:
            reasons.append(
                f"{packets['received_at_pi']}/{packets['expected']} packets reached the Pi"
            )
        return not reasons, reasons

    return evaluate


def _stability_criteria(minutes: int) -> dict[str, Any]:
    return {
        "duration_min": minutes,
        "resets": 0,
        "error_counters_unchanged": {k: list(v) for k, v in ERROR_COUNTERS.items()},
        "imu_fault": False,
        "heap_band_bytes": HEAP_BAND_BYTES,
        "heap_band_after_ms": WARM_UP_MS,
        "packets_to_pi_min": STABILITY_DELIVERY_MIN,
    }


CHECKS: dict[str, CheckSpec] = {
    "gnss": CheckSpec(
        "P2-R01", "GNSS fix, accuracy, and no stale fix", GNSS_CRITERIA, evaluate_gnss
    ),
    "imu": CheckSpec("P2-R02", "IMU at rest, orientation, disconnect", IMU_CRITERIA, evaluate_imu),
    "lipo": CheckSpec("P2-R03", "LiPo pack acceptance", LIPO_CRITERIA, evaluate_lipo),
    "battery": CheckSpec("P2-R04", "Battery reading accuracy", BATTERY_CRITERIA, evaluate_battery),
    "battery_life": CheckSpec(
        "P2-R05", "Runtime on the LiPo pack", BATTERY_LIFE_CRITERIA, evaluate_battery_life
    ),
    "inputs": CheckSpec("P2-R06", "Presses and buzzer patterns", INPUTS_CRITERIA, evaluate_inputs),
    "radio_p2p": CheckSpec(
        "P2-R07", "Point-to-point delivery and radio conformance", RADIO_CRITERIA, evaluate_radio
    ),
    "gateway_loopback": CheckSpec(
        "P2-R08", "1000-frame loopback and USB replug", LOOPBACK_CRITERIA, evaluate_loopback
    ),
    "wiring_rebuild": CheckSpec(
        "P2-R09", "Rebuild from the wiring document", WIRING_CRITERIA, evaluate_wiring
    ),
    "full_run": CheckSpec(
        "P2-G1", "30 minute full-phase run", _stability_criteria(30), _stability(1800)
    ),
    "smoke": CheckSpec(
        "P2-G2", "5 minute bench smoke test", _stability_criteria(5), _stability(300)
    ),
    # P3-G2: the same smoke test, rerun on the Phase 3 firmware.
    "smoke_phase3": CheckSpec(
        "P3-G2",
        "5 minute bench smoke test on the Phase 3 firmware",
        _stability_criteria(5),
        _stability(300),
        phase=3,
    ),
    **phase3.CHECKS,
}
