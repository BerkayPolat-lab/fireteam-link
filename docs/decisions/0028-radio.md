# 0028: Radio driver, front-end control, and power calibration

- **Status:** Accepted
- **Date:** 2026-11-26
- **Plan:** [Phase 2 plan, B8](../phase2-hardware-bringup-plan.md#b8-radio-through-radiolib-with-explicit-front-end-control)
- **Answers:** "Which radio driver both boards use, how the RF front ends are controlled, and the SX1262 power setting that gives 20 dBm at the antenna"

## Context

[Decision 0004](0004-lora-settings.md) fixes profile FL1: 915 MHz, 500 kHz, SF9, CR 4/5, 8 preamble symbols, sync word 0x12, explicit header, CRC on, low data rate optimization off, and 20 dBm at the antenna port.
Both boards put a front end with a power amplifier after the SX1262, so the chip's own setting is not the antenna power, and front-end control lines that are wrong or floating give links where transmit reports success and nothing is received.

## Decision

- Both boards drive the SX1262 through RadioLib 7.8.1 (`jgromes/radiolib`, pinned exactly in [`firmware/components/fl_radio/idf_component.yml`](../../firmware/components/fl_radio/idf_component.yml)) with its ESP-IDF HAL on SPI2 at 2 MHz, behind the C interface of [`fl_radio.h`](../../firmware/components/fl_radio/include/fl_radio.h).
  7.8.1 was the newest release with a few weeks of field use; 8.0.0 had just been released.
- The FreeRTOS tick is 1,000 Hz on both boards, which the HAL requires; `RADIOLIB_RELAX_RTOS_TICK` is not used.
- Every FL1 setting comes from the generated `constants.h`.
  The TCXO is powered at 1.8 V from DIO3, and DIO2 switches the RF path.
- Front-end control, from [decision 0021](0021-pin-assignments.md):
  - Tracker V2 and gateway V4.3 (KCT8103L): power and `CSD` high from boot; `CTX` is driven by RadioLib's RF switch table, high only while transmitting, so receive uses the LNA.
  - Gateway V4.2 (GC1109): power and `EN` high; `CPS` held high for the full PA; DIO2 drives `CTX`.
  The gateway revision is a Kconfig choice, reported in its boot record.
- Transmission does channel activity detection first, with up to 3 retries after a random 50 to 150 ms wait ([decision 0005](0005-retry-timing.md)); a channel still busy returns status 1, as `TX_RESULT` reports it.
- Only the task that owns the radio calls it; the DIO1 interrupt wakes that task only while the radio is listening.
- Configuration dump: the SX1262 cannot report its modulation settings back, so the dump gives the applied settings, the sync word registers 0x0740 and 0x0741 read back from the chip (0x14 and 0x24 for sync word 0x12), and the measured duration of the last transmission.
  The bench compares that duration with the FL1 airtime formula for its length, within 10%, which confirms spreading factor, bandwidth, coding rate, preamble, header mode, and CRC together on the real chip.
- Output power: `CONFIG_FL_RADIO_CHIP_POWER_DBM` (Kconfig, both boards) starts at 9 dBm, from the roughly 11 dB gain reported for these front ends at low input.
  The bench measures the conducted power at each board's antenna port through a fixed attenuator, sets the option so the port reads 20 dBm, and records the calibrated setting per board revision here.

| Board revision | `CONFIG_FL_RADIO_CHIP_POWER_DBM` | Measured at the antenna port |
| --- | --- | --- |
| Tracker V2 | 9 (starting value) | Not measured yet |
| Gateway V4.3 | 9 (starting value) | Not measured yet |
| Gateway V4.2 | 9 (starting value) | Not measured yet |

## Alternatives considered

| Option | Why not |
| --- | --- |
| Espressif's or a hand-written SX126x driver | RadioLib is the most used SX126x driver, has an ESP-IDF HAL, and runs on these boards in Meshtastic's ecosystem |
| RadioLib 8.0.0 | Released weeks before this decision; 7.8.1 has the same SX126x API with more field use |
| Leave the front end at reset state | Reported to give silent links on the V4 ([RadioLib #1665](https://github.com/jgromes/RadioLib/discussions/1665)) |
| Trust the chip's power setting | With about 11 dB of gain, a 20 dBm setting would put about 28 dBm on the antenna |

## Consequences

- Both boards share one radio component, so Phase 3 and Phase 4 add protocol logic, not radio code.
- Until the power is calibrated, boards transmit at an estimated 20 dBm; the bench check fails until each board's measurement is recorded.

## Departures

None.

## Verified by

- Phase 2: `firmware/common/test/p2_rand.c`: the CAD wait is uniform over 50 to 150 ms per spec section 1.
- Phase 2: `firmware/common/test/p2_bench_packet.c` and `commandpost/tests/bench/test_bench.py::test_bench_packet_matches_the_c_encoder`: the 45-byte bench packet decodes identically in C and Python.
- Phase 2: `commandpost/tests/bench/test_bench.py::test_sync_word_registers_for_fl1`
- CI: the Firmware job builds `fl_radio` into both images.
- Phase 2 bench: `tools/bench/radio_p2p.py`: 100 packets each way at 99% or better, both configuration dumps against FL1, and the conducted power of each board.
