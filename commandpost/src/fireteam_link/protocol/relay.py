"""Relay eligibility, checked on the header only (decisions 0005, 0010).

Relays cannot authenticate another tracker's packet, so they are bounded structurally: the hop
limit, a seen cache keyed by `(src, counter)`, and a token bucket per `(src, dst)`.
Rules run in the order of the security plan, and the first failing rule names the verdict.
"""

from collections import OrderedDict
from dataclasses import dataclass, field
from enum import StrEnum

from fireteam_link.protocol.constants import (
    ADDR_BROADCAST,
    HOP_LIMIT,
    RELAY_BUCKET_TOKENS,
    RELAY_REFILL_PER_S,
    SEEN_CACHE_ENTRIES,
    SEEN_CACHE_TTL_MS,
)
from fireteam_link.protocol.packet import Header, Malformed, parse_header


class RelayVerdict(StrEnum):
    RELAY = "relay"
    HEADER_INVALID = "header_invalid"  # rule 1: version, net_id, or length for the type
    NOT_RELAYABLE = "not_relayable"  # rule 2: own packet, addressed to us, or broadcast
    HOP_LIMIT = "hop_limit"  # rule 3
    SEEN = "seen"  # rule 4
    RATE_LIMITED = "rate_limited"  # rule 5


@dataclass
class SeenCache:
    """At most 32 `(src, counter)` entries, each kept 30 s; the oldest is evicted when full."""

    entries: OrderedDict[tuple[int, int], int] = field(default_factory=OrderedDict)

    def insert(self, src: int, counter: int, now_ms: int) -> bool:
        """Returns False if the transmission is already in the cache."""
        for key, inserted_at in list(self.entries.items()):
            if now_ms - inserted_at >= SEEN_CACHE_TTL_MS:
                del self.entries[key]
        if (src, counter) in self.entries:
            return False
        if len(self.entries) >= SEEN_CACHE_ENTRIES:
            self.entries.popitem(last=False)
        self.entries[(src, counter)] = now_ms
        return True


@dataclass
class _Bucket:
    tokens_milli: int
    updated_ms: int


@dataclass
class RelayBudget:
    """A bucket of 6 tokens per `(src, dst)`, refilling at one token per second."""

    buckets: dict[tuple[int, int], _Bucket] = field(default_factory=dict)

    def take(self, src: int, dst: int, now_ms: int) -> bool:
        full = RELAY_BUCKET_TOKENS * 1000
        bucket = self.buckets.setdefault((src, dst), _Bucket(full, now_ms))
        elapsed = max(0, now_ms - bucket.updated_ms)
        bucket.tokens_milli = min(full, bucket.tokens_milli + elapsed * RELAY_REFILL_PER_S)
        bucket.updated_ms = now_ms
        if bucket.tokens_milli < 1000:
            return False
        bucket.tokens_milli -= 1000
        return True


@dataclass
class Relay:
    """One tracker's relay state."""

    self_id: int
    net_id: int
    seen: SeenCache = field(default_factory=SeenCache)
    budget: RelayBudget = field(default_factory=RelayBudget)

    def check(self, packet: bytes, now_ms: int) -> RelayVerdict:
        try:
            h = parse_header(packet, expected_net_id=self.net_id)
        except Malformed:
            return RelayVerdict.HEADER_INVALID
        if self.self_id in (h.src, h.dst) or h.dst == ADDR_BROADCAST:
            return RelayVerdict.NOT_RELAYABLE
        if h.hop_count >= h.hop_limit or h.hop_limit > HOP_LIMIT:
            return RelayVerdict.HOP_LIMIT
        if not self.seen.insert(h.src, h.counter, now_ms):
            return RelayVerdict.SEEN
        if not self.budget.take(h.src, h.dst, now_ms):
            return RelayVerdict.RATE_LIMITED
        return RelayVerdict.RELAY


def relayed_copy(packet: bytes, relay_id: int) -> bytes:
    """The copy a relay transmits: `hop_count` + 1 and `last_hop` = relay; nothing else changes."""
    h: Header = parse_header(packet)
    hop = (h.hop_count + 1) | (h.hop_limit << 2)
    return packet[:8] + bytes((hop, relay_id)) + packet[10:]
