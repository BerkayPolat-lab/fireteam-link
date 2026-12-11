"""Loader for the tracker evaluation log, format 1 (protocol/tracker-log.md, decision 0041).

Every line is checked against the documented fields of its kind, and the first line that does
not match stops the load with a LogFormatError naming the file and line number, so a damaged or
misread log is never analysed silently.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

HEADER = "#fl-tracker-log,1"
FILE_PATTERN = re.compile(r"^L(\d{6})\.CSV$")

MESSAGE_TYPES = frozenset(
    {"STATUS", "SOS", "MAN_DOWN", "EVENT_ACK", "COMMAND", "COMMAND_ACK", "UNKNOWN"}
)
SOS_STATES = frozenset({"SOS_IDLE", "SOS_ACTIVE"})
MAN_DOWN_STATES = frozenset(
    {"MONITORING", "IMPACT_SEEN", "STILLNESS_CHECK", "COUNTDOWN", "ALARM_ACTIVE", "COOL_DOWN"}
)
ROWS = frozenset({f"S{i}" for i in range(1, 7)} | {f"M{i}" for i in range(1, 19)})
TX_RESULTS = frozenset({"ok", "busy", "error"})
STORE_STATUSES = frozenset({"unreadable", "newer_key", "write_failed"})
REJECT_REASONS = frozenset(
    {
        "truncated",
        "trailing_bytes",
        "unsupported_version",
        "unknown_type",
        "reserved_bits",
        "hop_fields",
        "wrong_network",
        "sender_or_direction",
        "duplicate",
        "stale",
        "auth_failed",
        "body_invalid",
    }
)
RELAY_VERDICTS = frozenset(
    {
        "relay",
        "relay_off",
        "relay_queue_full",
        "header_invalid",
        "not_relayable",
        "hop_limit",
        "seen",
        "rate_limited",
    }
)
RX_RESULTS = (
    frozenset({"accepted", "persist_failed", "state_error", "relay_only_drop"})
    | REJECT_REASONS
    | RELAY_VERDICTS
)

Value = int | str


class LogFormatError(ValueError):
    """A line that does not follow the format; `line_no` counts from 1, the header included."""

    def __init__(
        self, message: str, *, path: str | None = None, line_no: int | None = None
    ) -> None:
        where = ":".join(str(p) for p in (path, line_no) if p is not None)
        super().__init__(f"{where}: {message}" if where else message)
        self.path = path
        self.line_no = line_no


def _integer(low: int, high: int) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if not re.fullmatch(r"-?\d+", text):
            raise ValueError(f"{text!r} is not an integer")
        value = int(text)
        if not low <= value <= high:
            raise ValueError(f"{value} is outside {low} to {high}")
        return value

    return parse


def _one_of(names: frozenset[str]) -> Callable[[str], Value]:
    def parse(text: str) -> Value:
        if text not in names:
            raise ValueError(f"{text!r} is not one of {', '.join(sorted(names))}")
        return text

    return parse


def _text(text: str) -> Value:
    if not text:
        raise ValueError("empty field")
    return text


U8 = _integer(0, 0xFF)
U16 = _integer(0, 0xFFFF)
U32 = _integer(0, 0xFFFF_FFFF)
I16 = _integer(-0x8000, 0x7FFF)
I32 = _integer(-0x8000_0000, 0x7FFF_FFFF)
FLAG = _integer(0, 1)
MSG = _one_of(MESSAGE_TYPES)

# Field names and parsers after the five common fields, per kind (protocol/tracker-log.md).
KINDS: dict[str, tuple[tuple[str, Callable[[str], Value]], ...]] = {
    "boot": (
        ("reset_reason", _text),
        ("fw_version", _text),
        ("dev_id", U8),
        ("key_ver", U16),
        ("relay", FLAG),
        ("can_transmit", FLAG),
    ),
    "state_error": (("status", _one_of(STORE_STATUSES)),),
    "state": (
        ("row", _one_of(ROWS)),
        ("machine", _one_of(frozenset({"sos", "man_down"}))),
        ("from", _one_of(SOS_STATES | MAN_DOWN_STATES)),
        ("to", _one_of(SOS_STATES | MAN_DOWN_STATES)),
    ),
    "fault": (
        ("sensor", _one_of(frozenset({"imu"}))),
        ("raised", FLAG),
        ("man_down_state", _one_of(MAN_DOWN_STATES)),
    ),
    "motion": (("moving", FLAG),),
    "md_orientation": (
        ("threshold_deg", U8),
        ("pre_valid", FLAG),
        ("post_valid", FLAG),
        ("passed", FLAG),
        ("pre_x_mg", I32),
        ("pre_y_mg", I32),
        ("pre_z_mg", I32),
        ("post_x_mg", I32),
        ("post_y_mg", I32),
        ("post_z_mg", I32),
    ),
    "fix": (
        ("valid", FLAG),
        ("fix_time", U32),
        ("lat_e7", I32),
        ("lon_e7", I32),
        ("speed_cms", U16),
        ("hdop_x10", U16),
        ("sats", U8),
    ),
    "bat": (("battery_mv", U16), ("low", FLAG)),
    "tx": (
        ("type", MSG),
        ("counter", U32),
        ("logical_id", U16),
        ("attempt", U8),
        ("len", U8),
        ("result", _one_of(TX_RESULTS)),
    ),
    "relay": (
        ("type", MSG),
        ("src", U8),
        ("dst", U8),
        ("counter", U32),
        ("hop_count", U8),
        ("result", _one_of(TX_RESULTS)),
    ),
    "tx_blocked": (("type", MSG),),
    "rx": (
        ("type", MSG),
        ("src", U8),
        ("dst", U8),
        ("counter", U32),
        ("hop_count", U8),
        ("last_hop", U8),
        ("rssi_dbm_x10", I16),
        ("snr_db_x4", _integer(-128, 127)),
        ("result", _one_of(RX_RESULTS)),
    ),
    "event_ack": (("event_type", MSG), ("event_id", U16), ("matched", FLAG)),
    "cmd": (("cmd_id", U16), ("attempt", U8), ("ack_result", U8), ("new", FLAG)),
}


@dataclass(frozen=True)
class LogRecord:
    """One log line; `fields` holds the kind's fields by their documented names."""

    boot_id: int
    ms: int
    utc: int
    utc_age_ms: int
    kind: str
    fields: dict[str, Value]
    line_no: int

    @property
    def utc_time(self) -> float | None:
        """GNSS UTC seconds at this line, or None before the first fix of the boot."""
        return None if self.utc == 0 else self.utc + self.utc_age_ms / 1000

    def __getitem__(self, name: str) -> Value:
        return self.fields[name]


def parse_line(text: str, line_no: int = 0) -> LogRecord:
    """Parses one line (without its newline); raises ValueError when it does not match."""
    parts = text.split(",")
    if len(parts) < 5:
        raise ValueError(f"expected at least 5 fields, got {len(parts)}")
    boot_id, ms, utc, age, kind = parts[:5]
    if not re.fullmatch(r"[0-9a-f]{8}", boot_id):
        raise ValueError(f"boot_id {boot_id!r} is not 8 lowercase hex digits")
    spec = KINDS.get(kind)
    if spec is None:
        raise ValueError(f"unknown kind {kind!r}")
    values = parts[5:]
    if len(values) != len(spec):
        raise ValueError(f"{kind} has {len(spec)} fields after the kind, got {len(values)}")
    fields: dict[str, Value] = {}
    for (name, parse), value in zip(spec, values, strict=True):
        try:
            fields[name] = parse(value)
        except ValueError as exc:
            raise ValueError(f"{kind} field {name}: {exc}") from None
    uint64 = _integer(0, 2**64 - 1)
    return LogRecord(
        boot_id=int(boot_id, 16),
        ms=int(uint64(ms)),
        utc=int(U32(utc)),
        utc_age_ms=int(uint64(age)),
        kind=kind,
        fields=fields,
        line_no=line_no,
    )


def parse_lines(lines: Iterable[str], path: str | None = None) -> Iterator[LogRecord]:
    """Parses a log file's lines, the header first."""
    seen_header = False
    for line_no, raw in enumerate(lines, start=1):
        line = raw.rstrip("\r\n")
        if not seen_header:
            if line != HEADER:
                raise LogFormatError(
                    f"expected the header {HEADER!r}, got {line!r}", path=path, line_no=line_no
                )
            seen_header = True
            continue
        if not line:
            continue
        try:
            yield parse_line(line, line_no)
        except ValueError as exc:
            raise LogFormatError(str(exc), path=path, line_no=line_no) from None
    if not seen_header:
        raise LogFormatError("empty file: no header line", path=path)


def load_file(path: Path | str) -> list[LogRecord]:
    """Every record of one log file."""
    p = Path(path)
    with p.open(encoding="ascii", newline="") as f:
        return list(parse_lines(f, str(p)))


def log_files(directory: Path | str) -> list[Path]:
    """The log files in a copied `/log` directory, oldest first."""
    found: list[tuple[int, Path]] = []
    for path in Path(directory).iterdir():
        match = FILE_PATTERN.match(path.name)
        if match is not None:
            found.append((int(match.group(1)), path))
    return [path for _, path in sorted(found)]


def load_dir(directory: Path | str) -> list[LogRecord]:
    """Every record of a copied `/log` directory, in the order the tracker wrote them."""
    records: list[LogRecord] = []
    for path in log_files(directory):
        records.extend(load_file(path))
    return records


def boots(records: Iterable[LogRecord]) -> list[list[LogRecord]]:
    """Splits records into boots, in order; a boot_id that recurs later starts a new group."""
    groups: list[list[LogRecord]] = []
    for record in records:
        if not groups or groups[-1][0].boot_id != record.boot_id:
            groups.append([])
        groups[-1].append(record)
    return groups
