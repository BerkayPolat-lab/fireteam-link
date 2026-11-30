"""The Pi's keystore (decision 0007, `deploy/provisioning/README.md`).

`/etc/fireteam-link/keystore.json` is a JSON list with one entry per tracker. Ingest is the only
service that reads it, and it syncs everything except the key into the `devices` table.
"""

import json
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

from fireteam_link.protocol.constants import KEY_LEN, TRACKER_ID_MAX, TRACKER_ID_MIN
from fireteam_link.storage import record_change

_HEX_KEY: Final = re.compile(r"^[0-9a-f]{32}$")


class KeystoreError(ValueError):
    pass


@dataclass(frozen=True)
class KeyEntry:
    dev_id: int
    label: str
    key_ver: int
    aes_key: bytes
    enabled: bool

    def __repr__(self) -> str:  # never print a key
        return (
            f"KeyEntry(dev_id={self.dev_id}, label={self.label!r}, key_ver={self.key_ver}, "
            f"enabled={self.enabled})"
        )


@dataclass(frozen=True)
class Keystore:
    entries: dict[int, KeyEntry]

    def enabled(self, dev_id: int) -> KeyEntry | None:
        entry = self.entries.get(dev_id)
        return entry if entry is not None and entry.enabled else None

    @property
    def enabled_keys(self) -> dict[int, bytes]:
        return {d: e.aes_key for d, e in self.entries.items() if e.enabled}


def parse_keystore(data: Any) -> Keystore:
    if not isinstance(data, list):
        raise KeystoreError("the keystore is a JSON list")
    entries: dict[int, KeyEntry] = {}
    for i, item in enumerate(data):
        where = f"entry {i}"
        if not isinstance(item, dict) or set(item) != {
            "dev_id",
            "label",
            "key_ver",
            "aes_key",
            "enabled",
        }:
            raise KeystoreError(f"{where}: needs exactly dev_id, label, key_ver, aes_key, enabled")
        dev_id, label, key_ver = item["dev_id"], item["label"], item["key_ver"]
        aes_key, enabled = item["aes_key"], item["enabled"]
        if type(dev_id) is not int or not TRACKER_ID_MIN <= dev_id <= TRACKER_ID_MAX:
            raise KeystoreError(f"{where}: dev_id must be 1 to 253")
        if dev_id in entries:
            raise KeystoreError(f"{where}: dev_id {dev_id} appears twice")
        if not isinstance(label, str) or not 1 <= len(label) <= 16:
            raise KeystoreError(f"{where}: label must be 1 to 16 characters")
        if type(key_ver) is not int or not 0 <= key_ver <= 0xFFFF:
            raise KeystoreError(f"{where}: key_ver must be 0 to 65535")
        if not isinstance(aes_key, str) or not _HEX_KEY.match(aes_key):
            raise KeystoreError(f"{where}: aes_key must be 32 lowercase hex characters")
        if type(enabled) is not bool:
            raise KeystoreError(f"{where}: enabled must be true or false")
        key = bytes.fromhex(aes_key)
        assert len(key) == KEY_LEN
        entries[dev_id] = KeyEntry(dev_id, label, key_ver, key, enabled)
    return Keystore(entries)


def load_keystore(path: Path) -> Keystore:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise KeystoreError(f"cannot read {path}: {exc}") from exc
    return parse_keystore(data)


def device_view(entry: KeyEntry) -> dict[str, object]:
    """The `Device` shape of the API (openapi.yaml)."""
    return {"dev_id": entry.dev_id, "label": entry.label, "enabled": entry.enabled}


def sync_devices(db: sqlite3.Connection, keystore: Keystore, now_ms: int) -> list[int]:
    """Upserts `devices` from the keystore inside the caller's transaction.

    Devices missing from the keystore are disabled, never deleted, because other tables refer to
    them. Returns the change `seq` values written (one per device whose row changed).
    """
    seqs: list[int] = []
    existing = {
        int(r["dev_id"]): (str(r["label"]), int(r["key_ver"]), bool(r["enabled"]))
        for r in db.execute("SELECT dev_id, label, key_ver, enabled FROM devices")
    }
    for entry in keystore.entries.values():
        wanted = (entry.label, entry.key_ver, entry.enabled)
        if existing.get(entry.dev_id) == wanted:
            continue
        db.execute(
            "INSERT INTO devices (dev_id, label, key_ver, enabled, updated_at_ms) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT (dev_id) DO UPDATE SET label = excluded.label, "
            "key_ver = excluded.key_ver, enabled = excluded.enabled, "
            "updated_at_ms = excluded.updated_at_ms",
            (entry.dev_id, entry.label, entry.key_ver, int(entry.enabled), now_ms),
        )
        seqs.append(
            record_change(db, "device", str(entry.dev_id), "upsert", device_view(entry), now_ms)
        )
    for dev_id, (label, key_ver, enabled) in existing.items():
        if dev_id in keystore.entries or not enabled:
            continue
        db.execute(
            "UPDATE devices SET enabled = 0, updated_at_ms = ? WHERE dev_id = ?", (now_ms, dev_id)
        )
        gone = KeyEntry(dev_id, label, key_ver, b"\0" * KEY_LEN, False)
        seqs.append(record_change(db, "device", str(dev_id), "upsert", device_view(gone), now_ms))
    return seqs
