"""LoRa settings, airtime, and retry timing (plan.md Phase 1, Radio and firmware, 3 and 4)."""

import random

import pytest

from fireteam_link.protocol import channel_sim
from fireteam_link.protocol.airtime import (
    FL1,
    channel_load,
    message_sizes,
    time_on_air_ms,
)
from fireteam_link.protocol.constants import (
    COMMAND_MAX_ATTEMPTS,
    RADIO_BANDWIDTH_HZ,
    RADIO_CHANNEL_LOAD_BUDGET_PCT,
    RADIO_DWELL_LIMIT_MS,
    RADIO_FREQUENCY_HZ,
    RADIO_TX_POWER_DBM_AT_ANTENNA,
)
from fireteam_link.protocol.timing import (
    ack_delay_ms,
    command_wait_ms,
    mode_change_delay_ms,
    relay_delay_ms,
    status_interval_ms,
    urgent_wait_ms,
)

WORD_MIN, WORD_MAX = 0, (1 << 32) - 1


@pytest.mark.phase1
@pytest.mark.req("P1-R03")
@pytest.mark.decision("0004")
@pytest.mark.parametrize(("name", "size"), message_sizes().items())
def test_every_message_type_is_under_the_dwell_limit(name: str, size: int) -> None:
    assert time_on_air_ms(size) <= RADIO_DWELL_LIMIT_MS


@pytest.mark.phase1
@pytest.mark.req("P1-R03")
@pytest.mark.decision("0004")
def test_fl1_airtime_matches_the_decision_record() -> None:
    assert round(time_on_air_ms(45)) == 77  # STATUS
    assert round(time_on_air_ms(42)) == 72  # SOS and MAN_DOWN
    assert round(time_on_air_ms(78)) == 113  # longest COMMAND
    assert round(time_on_air_ms(29)) == 57  # EVENT_ACK and COMMAND_ACK


@pytest.mark.phase1
@pytest.mark.req("P1-R03")
@pytest.mark.decision("0004")
def test_known_formula_values() -> None:
    # Semtech's calculator: 10-byte payload, SF7 / 125 kHz, CR 4/5, explicit header, CRC on.
    from fireteam_link.protocol.airtime import LoraProfile

    assert time_on_air_ms(10, LoraProfile(7, 125_000)) == pytest.approx(41.216, abs=0.001)


@pytest.mark.phase1
@pytest.mark.req("P1-R03")
@pytest.mark.decision("0004")
@pytest.mark.parametrize("relays", [0, 1, 3])
def test_channel_load_within_budget(relays: int) -> None:
    load = channel_load(trackers=3, relays=relays)
    assert load.occupancy_pct <= RADIO_CHANNEL_LOAD_BUDGET_PCT


@pytest.mark.phase1
@pytest.mark.req("P1-R03")
@pytest.mark.decision("0004")
def test_profile_is_inside_the_915_band_and_power_limit() -> None:
    half_bw = RADIO_BANDWIDTH_HZ // 2
    assert RADIO_FREQUENCY_HZ - half_bw >= 902_000_000
    assert RADIO_FREQUENCY_HZ + half_bw <= 928_000_000
    assert RADIO_TX_POWER_DBM_AT_ANTENNA <= 30  # FCC 15.247 conducted limit
    assert FL1.spreading_factor == 9
    assert not FL1.low_data_rate_optimize


@pytest.mark.phase1
@pytest.mark.req("P1-R04")
@pytest.mark.decision("0005")
def test_wait_functions_cover_their_ranges() -> None:
    assert (status_interval_ms(True, WORD_MIN), status_interval_ms(True, WORD_MAX)) == (9000, 11000)
    assert (status_interval_ms(False, WORD_MIN), status_interval_ms(False, WORD_MAX)) == (
        54000,
        66000,
    )
    assert [urgent_wait_ms(a, WORD_MIN) for a in range(1, 7)] == [
        1500,
        3000,
        6000,
        11250,
        11250,
        11250,
    ]
    assert [urgent_wait_ms(a, WORD_MAX) for a in range(1, 7)] == [
        2500,
        5000,
        10000,
        18750,
        18750,
        18750,
    ]
    assert [command_wait_ms(a, 1 << 31) for a in range(1, 9)] == [
        3000,
        6000,
        12000,
        24000,
        30000,
        30000,
        30000,
        None,
    ]
    assert (command_wait_ms(1, WORD_MIN), command_wait_ms(1, WORD_MAX)) == (2400, 3600)
    assert (ack_delay_ms(WORD_MIN), ack_delay_ms(WORD_MAX)) == (0, 200)
    assert (relay_delay_ms(WORD_MIN), relay_delay_ms(WORD_MAX)) == (100, 400)
    assert (mode_change_delay_ms(WORD_MIN), mode_change_delay_ms(WORD_MAX)) == (0, 500)


@pytest.mark.phase1
@pytest.mark.req("P1-R04")
@pytest.mark.decision("0005")
def test_jitter_is_uniform_enough() -> None:
    rng = random.Random(3)
    waits = [urgent_wait_ms(1, rng.getrandbits(32)) for _ in range(20_000)]
    assert 1990 < sum(waits) / len(waits) < 2010


@pytest.mark.phase1
@pytest.mark.req("P1-R04")
@pytest.mark.decision("0005")
def test_channel_simulation_meets_latency_targets() -> None:
    s = channel_sim.summarize(trials=300, link_loss=0.1)
    assert s.direct_median_ms < 3000
    assert s.relayed_median_ms < 6000
    assert s.alerts_missing == 0
    assert s.unacked_events == 0  # every urgent retry series ended with its EVENT_ACK
    assert s.attempts_after_ack == 0  # and no SOS went on air after its ACK arrived
    assert s.max_command_attempts <= COMMAND_MAX_ATTEMPTS


@pytest.mark.phase1
@pytest.mark.req("P1-R04")
@pytest.mark.decision("0005")
def test_command_retries_stop_at_the_limit() -> None:
    assert channel_sim.command_limit_trial() == COMMAND_MAX_ATTEMPTS


@pytest.mark.phase1
@pytest.mark.req("P1-R04")
@pytest.mark.decision("0005")
def test_simulation_is_reproducible() -> None:
    assert channel_sim.run_trial(42) == channel_sim.run_trial(42)
