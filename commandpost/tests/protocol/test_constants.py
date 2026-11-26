"""The machine-readable constants file (plan.md Phase 1, Shared artifacts, milestone 2).

The file validates against its own schema, every constant in the spec's Appendix A appears in it
with the same value (and the other way round), and the Python reference uses the same values.
"""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from fireteam_link.protocol import constants as c

REPO = Path(__file__).resolve().parents[3]
CONSTANTS: dict[str, Any] = json.loads((REPO / "protocol/constants.json").read_text())
SCHEMA: dict[str, Any] = json.loads((REPO / "protocol/constants.schema.json").read_text())

pytestmark = [pytest.mark.phase1, pytest.mark.req("P1-R18"), pytest.mark.decision("0001")]


def _flatten(data: dict[str, Any]) -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in data.items():
        if key.startswith("$"):
            continue
        if isinstance(value, dict):
            for inner, v in value.items():
                flat[f"{key}.{inner}"] = v
        else:
            flat[key] = value
    return flat


def _appendix() -> dict[str, Any]:
    text = (REPO / "protocol/spec.md").read_text()
    start = text.index("<!-- constants-table:start -->")
    table = text[start : text.index("<!-- constants-table:end")]
    rows = re.findall(r"^\| `([^`]+)` \| `([^`]+)` \|", table, re.MULTILINE)
    return {name: json.loads(value) for name, value in rows}


def test_schema_is_valid() -> None:
    Draft202012Validator.check_schema(SCHEMA)


def test_constants_validate_against_schema() -> None:
    errors = sorted(e.message for e in Draft202012Validator(SCHEMA).iter_errors(CONSTANTS))
    assert errors == []


def test_schema_rejects_unknown_and_missing_keys() -> None:
    validator = Draft202012Validator(SCHEMA)
    extra = json.loads(json.dumps(CONSTANTS))
    extra["timing"]["status_moving_s"] = 10
    assert not validator.is_valid(extra)
    missing = json.loads(json.dumps(CONSTANTS))
    del missing["packet"]["tag_len"]
    assert not validator.is_valid(missing)


def test_spec_appendix_matches_constants_both_ways() -> None:
    assert _appendix() == _flatten(CONSTANTS)


def test_derived_values_are_consistent() -> None:
    p, b = CONSTANTS["packet"], CONSTANTS["body_len"]
    assert p["max_packet_len"] == p["header_len"] + b["COMMAND_MAX"] + p["tag_len"]
    assert b["COMMAND_MAX"] == b["COMMAND_MIN"] + p["max_command_text"]
    sec = CONSTANTS["security"]
    assert sec["counter_refill_remaining"] == sec["counter_block"] // 4
    assert sec["event_id_refill_remaining"] == sec["event_id_block"] // 4
    t = CONSTANTS["timing"]
    assert len(t["command_waits_ms"]) == t["command_max_attempts"] - 1


PYTHON_VALUES: dict[str, Any] = {
    "packet.protocol_version": c.PROTOCOL_VERSION,
    "packet.header_len": c.HEADER_LEN,
    "packet.aad_len": c.AAD_LEN,
    "packet.tag_len": c.TAG_LEN,
    "packet.nonce_len": c.NONCE_LEN,
    "packet.key_len": c.KEY_LEN,
    "packet.max_command_text": c.MAX_COMMAND_TEXT,
    "packet.max_packet_len": c.MAX_PACKET_LEN,
    "packet.addr_command_post": c.ADDR_COMMAND_POST,
    "packet.addr_broadcast": c.ADDR_BROADCAST,
    "packet.tracker_id_min": c.TRACKER_ID_MIN,
    "packet.tracker_id_max": c.TRACKER_ID_MAX,
    "packet.hop_limit": c.HOP_LIMIT,
    "packet.command_text_min_byte": c.COMMAND_TEXT_MIN_BYTE,
    "packet.command_text_max_byte": c.COMMAND_TEXT_MAX_BYTE,
    **{f"message_types.{m.name}": m.value for m in c.MsgType},
    **{f"body_len.{k}": v for k, v in c.BODY_LEN.items()},
    **{f"status_flags.{f.name}": f.value.bit_length() - 1 for f in c.StatusFlag},
    **{f"command_ack_results.{r.name}": r.value for r in c.CommandAckResult},
    **{f"directions.{d.name}": d.value for d in c.Direction},
    "framing.max_payload": c.FRAME_MAX_PAYLOAD,
    "framing.max_encoded": c.FRAME_MAX_ENCODED,
    "framing.rx_buffer": c.FRAME_RX_BUFFER,
    "framing.crc_poly": c.FRAME_CRC_POLY,
    "framing.crc_init": c.FRAME_CRC_INIT,
    "framing.baud": c.SERIAL_BAUD,
    "framing.tx_queue_len": c.GATEWAY_TX_QUEUE_LEN,
    "framing.cad_retries": c.CAD_RETRIES,
    "framing.cad_wait_min_ms": c.CAD_WAIT_MIN_MS,
    "framing.cad_wait_max_ms": c.CAD_WAIT_MAX_MS,
    "framing.heartbeat_interval_ms": c.HEARTBEAT_INTERVAL_MS,
    **{f"frame_types.{t.name}": t.value for t in c.FrameType},
    **{f"tx_status.{s.name}": s.value for s in c.TxStatus},
    "radio.profile_name": c.RADIO_PROFILE_NAME,
    "radio.profile_id": c.RADIO_PROFILE_ID,
    "radio.frequency_hz": c.RADIO_FREQUENCY_HZ,
    "radio.bandwidth_hz": c.RADIO_BANDWIDTH_HZ,
    "radio.spreading_factor": c.RADIO_SPREADING_FACTOR,
    "radio.coding_rate_denominator": c.RADIO_CODING_RATE_DENOMINATOR,
    "radio.preamble_symbols": c.RADIO_PREAMBLE_SYMBOLS,
    "radio.sync_word": c.RADIO_SYNC_WORD,
    "radio.explicit_header": c.RADIO_EXPLICIT_HEADER,
    "radio.phy_crc": c.RADIO_PHY_CRC,
    "radio.low_data_rate_optimize": c.RADIO_LOW_DATA_RATE_OPTIMIZE,
    "radio.tx_power_dbm_at_antenna": c.RADIO_TX_POWER_DBM_AT_ANTENNA,
    "radio.dwell_limit_ms": c.RADIO_DWELL_LIMIT_MS,
    "radio.channel_load_budget_pct": c.RADIO_CHANNEL_LOAD_BUDGET_PCT,
    "timing.status_moving_ms": c.STATUS_MOVING_MS,
    "timing.status_still_ms": c.STATUS_STILL_MS,
    "timing.status_jitter_pct": c.STATUS_JITTER_PCT,
    "timing.mode_change_jitter_max_ms": c.MODE_CHANGE_JITTER_MAX_MS,
    "timing.urgent_waits_ms": list(c.URGENT_WAITS_MS),
    "timing.urgent_jitter_pct": c.URGENT_JITTER_PCT,
    "timing.command_waits_ms": list(c.COMMAND_WAITS_MS),
    "timing.command_max_attempts": c.COMMAND_MAX_ATTEMPTS,
    "timing.command_jitter_pct": c.COMMAND_JITTER_PCT,
    "timing.command_stagger_ms": c.COMMAND_STAGGER_MS,
    "timing.ack_jitter_max_ms": c.ACK_JITTER_MAX_MS,
    "timing.relay_delay_min_ms": c.RELAY_DELAY_MIN_MS,
    "timing.relay_delay_max_ms": c.RELAY_DELAY_MAX_MS,
    "timing.seen_cache_ttl_ms": c.SEEN_CACHE_TTL_MS,
    "timing.seen_cache_entries": c.SEEN_CACHE_ENTRIES,
    "timing.comms_loss_intervals": c.COMMS_LOSS_INTERVALS,
    "timing.comms_loss_jitter_pct": c.COMMS_LOSS_JITTER_PCT,
    "timing.comms_loss_margin_ms": c.COMMS_LOSS_MARGIN_MS,
    "inputs.sos_hold_ms": c.SOS_HOLD_MS,
    "inputs.cancel_hold_ms": c.CANCEL_HOLD_MS,
    "inputs.button_poll_ms": c.BUTTON_POLL_MS,
    "inputs.button_debounce_ms": c.BUTTON_DEBOUNCE_MS,
    "inputs.imu_period_ms": c.IMU_PERIOD_MS,
    "inputs.imu_fault_after_reads": c.IMU_FAULT_AFTER_READS,
    "inputs.message_display_ms": c.MESSAGE_DISPLAY_MS,
    "inputs.message_history": c.MESSAGE_HISTORY,
    "man_down.impact_threshold_mg": c.MD_IMPACT_THRESHOLD_MG,
    "man_down.orientation_change_deg": c.MD_ORIENTATION_CHANGE_DEG,
    "man_down.orientation_window_ms": c.MD_ORIENTATION_WINDOW_MS,
    "man_down.pre_impact_mean_ms": c.MD_PRE_IMPACT_MEAN_MS,
    "man_down.stillness_ms": c.MD_STILLNESS_MS,
    "man_down.stillness_accel_std_mg": c.MD_STILLNESS_ACCEL_STD_MG,
    "man_down.stillness_gyro_dps": c.MD_STILLNESS_GYRO_DPS,
    "man_down.countdown_ms": c.MD_COUNTDOWN_MS,
    "man_down.cool_down_ms": c.MD_COOL_DOWN_MS,
    "man_down.moving_speed_cms": c.MOTION_MOVING_SPEED_CMS,
    "man_down.moving_accel_std_mg": c.MOTION_MOVING_ACCEL_STD_MG,
    "man_down.moving_window_ms": c.MOTION_MOVING_WINDOW_MS,
    "man_down.still_hold_ms": c.MOTION_STILL_HOLD_MS,
    "security.counter_block": c.COUNTER_BLOCK,
    "security.counter_refill_remaining": c.COUNTER_REFILL_REMAINING,
    "security.replay_window": c.REPLAY_WINDOW,
    "security.event_id_block": c.EVENT_ID_BLOCK,
    "security.event_id_refill_remaining": c.EVENT_ID_REFILL_REMAINING,
    "security.event_retry_horizon_ms": c.EVENT_RETRY_HORIZON_MS,
    "security.command_id_window": c.COMMAND_ID_WINDOW,
    "security.relay_bucket_tokens": c.RELAY_BUCKET_TOKENS,
    "security.relay_refill_per_s": c.RELAY_REFILL_PER_S,
}


@pytest.mark.decision("0002")
@pytest.mark.decision("0003")
@pytest.mark.decision("0004")
@pytest.mark.decision("0005")
@pytest.mark.decision("0006")
@pytest.mark.decision("0008")
@pytest.mark.decision("0009")
@pytest.mark.decision("0011")
@pytest.mark.parametrize("name", sorted(PYTHON_VALUES))
def test_python_reference_matches_constants(name: str) -> None:
    assert PYTHON_VALUES[name] == _flatten(CONSTANTS)[name]


def test_python_reference_covers_every_wire_and_device_constant() -> None:
    device_sections = {k for k in _flatten(CONSTANTS) if not k.startswith(("pi.", "format"))}
    assert device_sections == set(PYTHON_VALUES)
