"""Retry, backoff, and jitter (decision 0005).

Every function is pure: the caller passes the random draw (`esp_random()` on the device, a seeded
generator on the host), so tests can pin the result. A random word is a 32-bit unsigned value,
mapped uniformly onto the jitter range.
"""

from fireteam_link.protocol.constants import (
    ACK_JITTER_MAX_MS,
    COMMAND_JITTER_PCT,
    COMMAND_MAX_ATTEMPTS,
    COMMAND_WAITS_MS,
    MODE_CHANGE_JITTER_MAX_MS,
    RELAY_DELAY_MAX_MS,
    RELAY_DELAY_MIN_MS,
    STATUS_JITTER_PCT,
    STATUS_MOVING_MS,
    STATUS_STILL_MS,
    URGENT_JITTER_PCT,
    URGENT_WAITS_MS,
)

WORD_SPAN = 1 << 32


def _uniform(low: int, high: int, random_word: int) -> int:
    """Maps a 32-bit word onto the integers low..high inclusive."""
    if not 0 <= random_word < WORD_SPAN:
        raise ValueError("random_word must be a 32-bit unsigned value")
    return low + (random_word * (high - low + 1)) // WORD_SPAN


def _jittered(base_ms: int, pct: int, random_word: int) -> int:
    spread = base_ms * pct // 100
    return _uniform(base_ms - spread, base_ms + spread, random_word)


def status_interval_ms(moving: bool, random_word: int) -> int:
    """10 s moving or 60 s still, each +-10%."""
    return _jittered(
        STATUS_MOVING_MS if moving else STATUS_STILL_MS, STATUS_JITTER_PCT, random_word
    )


def mode_change_delay_ms(random_word: int) -> int:
    return _uniform(0, MODE_CHANGE_JITTER_MAX_MS, random_word)


def urgent_wait_ms(attempt: int, random_word: int) -> int:
    """Wait after urgent attempt `attempt` (1-based): 2, 4, 8, then 15 s forever, +-25%."""
    if attempt < 1:
        raise ValueError("attempts start at 1")
    base = URGENT_WAITS_MS[min(attempt, len(URGENT_WAITS_MS)) - 1]
    return _jittered(base, URGENT_JITTER_PCT, random_word)


def command_wait_ms(attempt: int, random_word: int) -> int | None:
    """Wait after command attempt `attempt`; None after the 8th (the delivery is unconfirmed)."""
    if attempt < 1:
        raise ValueError("attempts start at 1")
    if attempt >= COMMAND_MAX_ATTEMPTS:
        return None
    return _jittered(COMMAND_WAITS_MS[attempt - 1], COMMAND_JITTER_PCT, random_word)


def ack_delay_ms(random_word: int) -> int:
    return _uniform(0, ACK_JITTER_MAX_MS, random_word)


def relay_delay_ms(random_word: int) -> int:
    return _uniform(RELAY_DELAY_MIN_MS, RELAY_DELAY_MAX_MS, random_word)
