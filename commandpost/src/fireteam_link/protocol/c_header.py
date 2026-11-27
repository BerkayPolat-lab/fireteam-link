"""Generates the firmware's C constants header from `protocol/constants.json`.

The header is committed so the firmware builds without Python; CI fails if it is out of date.

    uv run python -m fireteam_link.protocol.c_header            # rewrite the header
    uv run python -m fireteam_link.protocol.c_header --check    # exit 1 if it would change

Every constant becomes `FL_<SECTION>_<NAME>`, for example `packet.header_len` becomes
`FL_PACKET_HEADER_LEN`. Integers are written as signed or unsigned literals, booleans as `1` or
`0`, strings as string literals, and lists as `<NAME>_COUNT` plus a brace initializer
`<NAME>_INIT`, because C has no portable array constant.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[4]
CONSTANTS = REPO / "protocol" / "constants.json"
DEFAULT_OUT = REPO / "firmware" / "common" / "include" / "fl" / "constants.h"


def macro_name(path: str) -> str:
    return "FL_" + re.sub(r"[^A-Za-z0-9]+", "_", path).upper()


def literal(value: Any) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return f"{value}u" if value >= 0 else f"({value})"
    if isinstance(value, str):
        return json.dumps(value)
    raise TypeError(f"unsupported constant type {type(value).__name__}")


def flatten(data: dict[str, Any]) -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    for key, value in data.items():
        if key.startswith("$"):
            continue
        if isinstance(value, dict):
            items += [(f"{key}.{inner}", v) for inner, v in value.items()]
        else:
            items.append((key, value))
    return items


def render(data: dict[str, Any]) -> str:
    lines = [
        "/*",
        " * Generated from protocol/constants.json by",
        " * `uv run python -m fireteam_link.protocol.c_header` in commandpost/.",
        " * Do not edit by hand; CI fails if this file differs from the generator's output.",
        " */",
        "#ifndef FL_CONSTANTS_H",
        "#define FL_CONSTANTS_H",
        "",
    ]
    section = ""
    for path, value in flatten(data):
        head = path.split(".")[0] if "." in path else ""
        if head != section:
            lines += ["", f"/* {head} */"] if head else []
            section = head
        name = macro_name(path)
        if isinstance(value, list):
            lines.append(f"#define {name}_COUNT {len(value)}u")
            lines.append(f"#define {name}_INIT {{{', '.join(literal(v) for v in value)}}}")
        else:
            lines.append(f"#define {name} {literal(value)}")
    lines += ["", "#endif /* FL_CONSTANTS_H */", ""]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--check", action="store_true", help="fail if the header would change")
    args = parser.parse_args(argv)
    text = render(json.loads(CONSTANTS.read_text()))
    if args.check:
        if not args.out.exists() or args.out.read_text() != text:
            print(f"{args.out} is out of date; regenerate it.", file=sys.stderr)
            return 1
        print(f"Checked {args.out}")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    print(f"Wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
