"""The one-shot `migrate` unit: `python -m fireteam_link.storage.migrate --db PATH`."""

import argparse
import logging
from pathlib import Path

from fireteam_link.storage.db import SCHEMA_VERSION, migrate

DEFAULT_DB = Path("/var/lib/fireteam-link/fireteam.db")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help=f"default: {DEFAULT_DB}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    start = migrate(args.db)
    logging.getLogger("fireteam_link.migrate").info(
        "%s: schema version %d -> %d", args.db, start, SCHEMA_VERSION
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
