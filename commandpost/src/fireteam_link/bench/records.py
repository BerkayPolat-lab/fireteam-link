"""Machine-readable records the bring-up firmware prints: one `@{...}` JSON object per line.

The tracker prints them on its USB console; the gateway sends them inside LOG frames.
Anything else on the line or the port (log text, the console prompt) is ignored.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from typing import Any

PREFIX = "@{"


def parse_record(line: str) -> dict[str, Any] | None:
    """The record on this line, or None when the line holds no well-formed record."""
    start = line.find(PREFIX)
    if start < 0:
        return None
    text = line[start + 1 :].strip()
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return None
    return value if isinstance(value, dict) and "t" in value else None


def parse_records(lines: Iterable[str]) -> Iterator[dict[str, Any]]:
    for line in lines:
        record = parse_record(line)
        if record is not None:
            yield record
