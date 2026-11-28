# 0004: LoRa settings (radio profile FL1)

- **Status:** Accepted
- **Date:** 2026-11-19
- **Plan:** [Radio and firmware plan, section 6 (D3)](../phase1-radio-firmware-plan.md#6-d3-lora-settings)
- **Answers:** "LoRa settings"

## Context

Trackers and the gateway share one SX1262-based 915 MHz LoRa channel.
The proposal requires at least 90% packet delivery at 300 m line of sight, alert latency under 3 s direct and 6 s relayed, and 12 h of battery life.
The settings must stay within US 902 to 928 MHz rules without a formal regulatory check in this phase.

## Decision

Radio profile `FL1` ([spec section 7](../../protocol/spec.md#7-radio-profile-fl1)):

| Setting | Value |
| --- | --- |
| Frequency | 915.0 MHz, single channel |
| Bandwidth | 500 kHz |
| Spreading factor | 9 |
| Coding rate | 4/5 |
| Preamble | 8 symbols |
| Sync word | `0x12` (private) |
| Header and CRC | Explicit header, PHY CRC on, low data rate optimization off |
| TX power | 20 dBm at the antenna port on every board |
| Receiver mode | Continuous receive between transmissions |

- Both boards have a front-end module after the SX1262, so the chip setting is 20 dBm minus the front end's gain, measured per board type in Phase 2; capping every board at 20 dBm keeps links symmetric.
- The regulatory dwell limit checked by the airtime script is 400 ms, the conservative FCC 15.247 per-channel dwell figure the plan quotes.
- The channel-load budget is 10% occupancy.
- FL1 airtimes from the Semtech SX126x formula: `STATUS` 77 ms (45 B), `SOS` and `MAN_DOWN` 72 ms (42 B), the longest `COMMAND` 113 ms (78 B), and both acknowledgments 57 ms (29 B).
- Three trackers at the moving cadence with one relay occupy 3.85% of airtime (2.31% with no relay, 6.94% if all three relay).
- Link budget at 300 m: about 81 dB free-space loss, a received level near -61 dBm, and about 60 dB of margin against the approximate -123 dBm sensitivity.

## Alternatives considered

| Aspect | SF9 / 500 kHz (chosen) | SF9 / 125 kHz |
| --- | --- | --- |
| Sensitivity | About -123 dBm | About -129 dBm |
| `STATUS` airtime | 77 ms | 308 ms |
| Longest `COMMAND` | 113 ms | 452 ms, over the 400 ms dwell limit |
| Collision exposure and TX energy | Low | 4x higher |
| Channel plan | Wideband single channel | Narrowband; US rules expect hopping at full power |
| Range need at 300 m | Met with large margin | Margin not needed |

SF7 / 125 kHz (92 ms `STATUS`) and SF10 at either bandwidth were also tabulated; none beat FL1 on airtime and margin together.

## Consequences

- Every message type is far below the dwell limit, so command text keeps its full 48 characters.
- Range beyond about 1 km is not a design goal; the relay extends coverage instead.
- Phase 2 must confirm the TCXO voltage, the front-end gain, any front-end control pins, and the time on air reported by RadioLib.
- RadioLib's ESP-IDF HAL needs a 1000 Hz FreeRTOS tick or `RADIOLIB_RELAX_RTOS_TICK`, chosen during radio bring-up.

## Departures

- The plan's airtime table used a 44-byte `STATUS` and gave 72 ms; with the corrected 45-byte `STATUS` ([0002](0002-packet-layout.md)) the figure is 77 ms, and SF9 / 125 kHz is 308 ms instead of 288 ms.
- The plan estimated "about 2%" channel load without relays; the script computes 2.31% and records 3.85% with one relay against an explicit 10% budget.

## Verified by

- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_every_message_type_is_under_the_dwell_limit`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_fl1_airtime_matches_the_decision_record`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_known_formula_values`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_channel_load_within_budget`
- Phase 1: `commandpost/tests/protocol/test_radio_timing.py::test_profile_is_inside_the_915_band_and_power_limit`
- Phase 1: `uv run python -m fireteam_link.protocol.airtime` prints the airtime and channel-load table.
- CI: the Command post job runs `uv run pytest --cov`, which includes every test above.
- Phase 2 bench: RadioLib time on air against this table, front-end gain per board, and a 300 m range walk logging RSSI and SNR from `RADIO_RX`.
- Phase 12 bench: delivery of at least 90% at 300 m in the field evaluation.
