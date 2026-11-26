"""The plain 45-byte bench packet of the Phase 2 firmware (fl/bench_packet.h in firmware/common)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Final

MAGIC: Final = b"FLB2"
LENGTH: Final = 45
KIND_PERIODIC: Final = 1
KIND_COMMANDED: Final = 2
FLAG_FIX_VALID: Final = 0x01
FLAG_LOW_BATTERY: Final = 0x20
FLAG_IMU_FAULT: Final = 0x80

_LAYOUT: Final = struct.Struct("<4sBBIIHBBii")


class BenchPacketError(ValueError):
    pass


@dataclass(frozen=True)
class BenchPacket:
    sender: int
    kind: int
    seq: int
    uptime_ms: int
    battery_mv: int
    flags: int
    sats: int
    lat_e7: int
    lon_e7: int

    def encode(self) -> bytes:
        head = _LAYOUT.pack(
            MAGIC,
            self.sender,
            self.kind,
            self.seq,
            self.uptime_ms,
            self.battery_mv,
            self.flags,
            self.sats,
            self.lat_e7,
            self.lon_e7,
        )
        return head + bytes(LENGTH - len(head))

    @classmethod
    def decode(cls, data: bytes) -> BenchPacket:
        if len(data) != LENGTH:
            raise BenchPacketError(f"bench packets are {LENGTH} bytes, got {len(data)}")
        magic, *fields = _LAYOUT.unpack_from(data)
        if magic != MAGIC:
            raise BenchPacketError("not a bench packet")
        if any(data[_LAYOUT.size :]):
            raise BenchPacketError("padding is not zero")
        return cls(*fields)

    @property
    def fix_valid(self) -> bool:
        return bool(self.flags & FLAG_FIX_VALID)


def is_bench_packet(data: bytes) -> bool:
    return len(data) == LENGTH and data[:4] == MAGIC
