"""Connections, transactions, and migrations (decision 0015, spec section 11)."""

import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import resources
from pathlib import Path
from typing import Final

from fireteam_link.protocol.constants import PI_SQLITE_BUSY_TIMEOUT_MS
from fireteam_link.storage.ownership import install_owner_guard

_MIGRATION_NAME: Final = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")


class SchemaVersionError(RuntimeError):
    """The database is not at the schema version this code expects; run the migrate unit."""


def _migrations() -> list[tuple[int, str]]:
    found: list[tuple[int, str]] = []
    for entry in resources.files("fireteam_link.storage.migrations").iterdir():
        match = _MIGRATION_NAME.match(entry.name)
        if match:
            found.append((int(match.group(1)), entry.read_text(encoding="utf-8")))
    found.sort()
    numbers = [n for n, _ in found]
    if numbers != list(range(1, len(numbers) + 1)):
        raise RuntimeError(f"migrations must be numbered 1, 2, 3, ... without gaps: {numbers}")
    return found


SCHEMA_VERSION: Final = len(_migrations())


def now_ms() -> int:
    """Wall-clock time in integer milliseconds since the Unix epoch, as stored in `*_ms`."""
    return time.time_ns() // 1_000_000


def _set_pragmas(db: sqlite3.Connection) -> None:
    db.execute("PRAGMA journal_mode = WAL")
    db.execute("PRAGMA synchronous = FULL")  # a used downlink counter must survive a power cut
    db.execute("PRAGMA foreign_keys = ON")
    db.execute(f"PRAGMA busy_timeout = {PI_SQLITE_BUSY_TIMEOUT_MS}")


def _open(path: Path | str) -> sqlite3.Connection:
    # Autocommit mode: transactions are explicit (`transaction`), never implicit.
    db = sqlite3.connect(path, autocommit=True, check_same_thread=False)
    db.row_factory = sqlite3.Row
    _set_pragmas(db)
    return db


def user_version(db: sqlite3.Connection) -> int:
    return int(db.execute("PRAGMA user_version").fetchone()[0])


def migrate(path: Path | str) -> int:
    """Brings the database to `SCHEMA_VERSION` and returns the version it started from.

    Each migration runs in its own transaction together with its `user_version` update, so a
    failed migration leaves the previous version intact.
    """
    db = _open(path)
    try:
        start = user_version(db)
        if start > SCHEMA_VERSION:
            raise SchemaVersionError(f"database is at {start}, newer than {SCHEMA_VERSION}")
        for number, sql in _migrations():
            if number <= start:
                continue
            db.execute("BEGIN IMMEDIATE")
            try:
                for statement in _split_statements(sql):
                    db.execute(statement)
                db.execute(f"PRAGMA user_version = {number}")
                db.execute("COMMIT")
            except BaseException:
                db.execute("ROLLBACK")
                raise
        return start
    finally:
        db.close()


def _split_statements(sql: str) -> list[str]:
    """Splits a migration into complete statements (sqlite3 has no transactional executescript)."""
    statements: list[str] = []
    pending = ""
    for line in sql.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            if pending.strip():
                statements.append(pending)
            pending = ""
    if pending.strip() and not all(
        part.strip().startswith("--") for part in pending.strip().splitlines()
    ):
        raise ValueError("migration ends with an incomplete statement")
    return statements


def connect(path: Path | str, service: str) -> sqlite3.Connection:
    """Opens the database for `service`: pragmas, the owner guard, and a version check."""
    db = _open(path)
    version = user_version(db)
    if version != SCHEMA_VERSION:
        db.close()
        raise SchemaVersionError(
            f"database schema is at version {version}, expected {SCHEMA_VERSION}; run migrate"
        )
    install_owner_guard(db, service)
    return db


@contextmanager
def transaction(db: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """`BEGIN IMMEDIATE` ... `COMMIT`, rolled back on any exception."""
    db.execute("BEGIN IMMEDIATE")
    try:
        yield db
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise
