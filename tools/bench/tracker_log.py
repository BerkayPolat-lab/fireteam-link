"""P3-R10 on hardware: copy a tracker's evaluation log over USB and load it.

Needs the bench build (sdkconfig.bench). The files are written to --out (one L*.CSV per file on
the tracker, exactly as stored) and then loaded with fireteam_link.analysis.tracker_log, which
the Phase 12 evaluation reuses (decision 0041).
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path

from _common import finish, open_tracker, parser, run

from fireteam_link.analysis.tracker_log import LogFormatError, load_dir
from fireteam_link.bench.link import TrackerConsole


def dump(tracker: TrackerConsole, out: Path, seconds: float = 300.0) -> int:
    """Copies every log file into `out` and returns the number of lines."""
    out.mkdir(parents=True, exist_ok=True)
    files: dict[int, list[str]] = {}
    tracker.command("log dump")

    def collect(record: dict[str, object]) -> bool:
        if record["t"] == "log_line":
            files.setdefault(int(str(record["file"])), []).append(str(record["line"]))
        return record["t"] in ("log_end", "error")

    end = tracker.read_until(collect, seconds)
    if end is None or end["t"] != "log_end":
        raise RuntimeError(f"log dump did not finish: {end}")
    for index, lines in files.items():
        (out / f"L{index:06d}.CSV").write_text("".join(f"{line}\n" for line in lines))
    total = sum(len(lines) for lines in files.values())
    if total != int(str(end["lines"])):
        raise RuntimeError(f"received {total} lines, the tracker sent {end['lines']}")
    return total


def main() -> int:
    p = parser("tracker_log", tracker=True, gateway=False)
    p.add_argument("--out", type=Path, required=True, help="folder for the copied files")
    args = p.parse_args()
    tracker = open_tracker(args)
    lines = dump(tracker, args.out)
    tracker.close()
    errors: list[str] = []
    kinds: Counter[str] = Counter()
    try:
        records = load_dir(args.out)
        kinds.update(r.kind for r in records)
    except LogFormatError as exc:
        errors.append(str(exc))
    files = len(list(args.out.glob("L*.CSV")))
    print(f"{lines} lines in {files} files copied to {args.out}")
    measurements = {"files": files, "lines": lines, "kinds": dict(kinds), "errors": errors}
    return finish("tracker_log", args, measurements)


if __name__ == "__main__":
    run(main)
