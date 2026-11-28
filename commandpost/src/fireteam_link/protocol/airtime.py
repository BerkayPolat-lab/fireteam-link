"""LoRa time on air and channel load (decision 0004).

Uses the Semtech SX126x time-on-air formula for spreading factors 7 to 12:

    T_sym = 2^SF / BW
    T_preamble = (n_preamble + 4.25) * T_sym
    n_payload = 8 + max(ceil((8 PL - 4 SF + 28 + 16 CRC - 20 IH) / (4 (SF - 2 DE))) * (CR + 4), 0)

with IH = 0 for an explicit header, CRC = 1 when the PHY CRC is on, DE = 1 for low data rate
optimization, and CR = 1 for coding rate 4/5. Run as a script to print the airtime table and
the channel budget:

    uv run python -m fireteam_link.protocol.airtime
"""

import math
from dataclasses import dataclass

from fireteam_link.protocol.constants import (
    BODY_LEN,
    HEADER_LEN,
    MAX_PACKET_LEN,
    RADIO_BANDWIDTH_HZ,
    RADIO_CHANNEL_LOAD_BUDGET_PCT,
    RADIO_CODING_RATE_DENOMINATOR,
    RADIO_DWELL_LIMIT_MS,
    RADIO_EXPLICIT_HEADER,
    RADIO_LOW_DATA_RATE_OPTIMIZE,
    RADIO_PHY_CRC,
    RADIO_PREAMBLE_SYMBOLS,
    RADIO_SPREADING_FACTOR,
    STATUS_MOVING_MS,
    TAG_LEN,
    MsgType,
)


@dataclass(frozen=True)
class LoraProfile:
    spreading_factor: int
    bandwidth_hz: int
    coding_rate_denominator: int = RADIO_CODING_RATE_DENOMINATOR
    preamble_symbols: int = RADIO_PREAMBLE_SYMBOLS
    explicit_header: bool = RADIO_EXPLICIT_HEADER
    phy_crc: bool = RADIO_PHY_CRC
    low_data_rate_optimize: bool = RADIO_LOW_DATA_RATE_OPTIMIZE

    @property
    def label(self) -> str:
        return f"SF{self.spreading_factor} / {self.bandwidth_hz // 1000} kHz"


FL1 = LoraProfile(RADIO_SPREADING_FACTOR, RADIO_BANDWIDTH_HZ)

COMPARED_PROFILES = (
    LoraProfile(7, 125_000),
    LoraProfile(9, 125_000),
    LoraProfile(10, 125_000),
    FL1,
    LoraProfile(10, 500_000),
)


def time_on_air_ms(payload_len: int, profile: LoraProfile = FL1) -> float:
    sf = profile.spreading_factor
    if not 7 <= sf <= 12:
        raise ValueError("formula valid for SF7 to SF12")
    t_sym_ms = (2**sf) / profile.bandwidth_hz * 1000
    t_preamble = (profile.preamble_symbols + 4.25) * t_sym_ms
    ih = 0 if profile.explicit_header else 1
    crc = 1 if profile.phy_crc else 0
    de = 1 if profile.low_data_rate_optimize else 0
    cr = profile.coding_rate_denominator - 4
    numerator = 8 * payload_len - 4 * sf + 28 + 16 * crc - 20 * ih
    n_payload = 8 + max(math.ceil(numerator / (4 * (sf - 2 * de))) * (cr + 4), 0)
    return float(t_preamble + n_payload * t_sym_ms)


def packet_len(msg_type: MsgType, text_len: int = 0) -> int:
    if msg_type is MsgType.COMMAND:
        return HEADER_LEN + BODY_LEN["COMMAND_MIN"] + text_len + TAG_LEN
    return HEADER_LEN + BODY_LEN[msg_type.name] + TAG_LEN


def message_sizes() -> dict[str, int]:
    """Every message type at its largest size."""
    sizes = {t.name: packet_len(t) for t in MsgType if t is not MsgType.COMMAND}
    sizes["COMMAND"] = MAX_PACKET_LEN
    return sizes


@dataclass(frozen=True)
class ChannelLoad:
    trackers: int
    relays: int
    copies_per_interval: int
    occupancy_pct: float
    aloha_collision_pct: float  # probability that one packet overlaps another, pure ALOHA


def channel_load(trackers: int = 3, relays: int = 1) -> ChannelLoad:
    """Normal cadence: every tracker sends `STATUS` every 10 s while moving.

    Each relay rebroadcasts once every packet it did not originate, so `relays` relays add
    `relays x (trackers - 1)` copies per interval.
    """
    copies = trackers + relays * (trackers - 1)
    occupancy = copies * time_on_air_ms(packet_len(MsgType.STATUS)) / STATUS_MOVING_MS
    collision = 1 - math.exp(-2 * occupancy)
    return ChannelLoad(trackers, relays, copies, occupancy * 100, collision * 100)


def main() -> None:
    print("Time on air (ms), explicit header, CRC on, CR 4/5, preamble 8")
    sizes = {"STATUS": packet_len(MsgType.STATUS), "max COMMAND": MAX_PACKET_LEN, "ACK": 29}
    print("| Profile | " + " | ".join(f"{k} ({v} B)" for k, v in sizes.items()) + " |")
    for p in COMPARED_PROFILES:
        cells = " | ".join(f"{time_on_air_ms(v, p):.0f}" for v in sizes.values())
        print(f"| {p.label} | {cells} |")
    print(f"\nFL1, every message type at its largest (dwell limit {RADIO_DWELL_LIMIT_MS} ms):")
    for name, size in message_sizes().items():
        print(f"  {name:12} {size:3} B  {time_on_air_ms(size):6.1f} ms")
    for relays in (0, 1, 3):
        load = channel_load(3, relays)
        print(
            f"\n3 trackers, {relays} relay(s): {load.copies_per_interval} copies per 10 s, "
            f"occupancy {load.occupancy_pct:.2f}% (budget {RADIO_CHANNEL_LOAD_BUDGET_PCT}%), "
            f"ALOHA collision {load.aloha_collision_pct:.1f}%"
        )


if __name__ == "__main__":
    main()
