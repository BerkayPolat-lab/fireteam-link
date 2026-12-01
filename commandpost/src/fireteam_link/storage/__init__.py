"""SQLite access shared by every service (decisions 0013, 0015).

- `connect` opens the database with the spec's pragmas and installs the owner guard, an SQLite
  authorizer that denies writes to tables the service does not own.
- `migrate` applies the numbered SQL files in `migrations/`; only the one-shot `migrate` unit
  calls it, and every other service refuses to run against an unexpected `user_version`.
- `record_change` appends a `changes` row inside the writer's transaction, so the API can push a
  change only after it is committed.
"""

from fireteam_link.storage.changes import record_change
from fireteam_link.storage.db import (
    SCHEMA_VERSION,
    SchemaVersionError,
    connect,
    migrate,
    now_ms,
    transaction,
)
from fireteam_link.storage.ownership import OWNERS, SERVICES, install_owner_guard

__all__ = [
    "OWNERS",
    "SCHEMA_VERSION",
    "SERVICES",
    "SchemaVersionError",
    "connect",
    "install_owner_guard",
    "migrate",
    "now_ms",
    "record_change",
    "transaction",
]
