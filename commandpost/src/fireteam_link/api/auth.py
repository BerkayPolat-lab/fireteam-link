"""Hashed operator credentials and SQLite sessions (decision 0018)."""

import base64
import hashlib
import hmac
import secrets
import sqlite3
import stat
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from fireteam_link.protocol.constants import (
    PI_LOGIN_FAILURE_WINDOW_S,
    PI_LOGIN_FAILURES_ALLOWED,
    PI_LOGIN_LOCKOUT_INITIAL_S,
    PI_LOGIN_LOCKOUT_MAX_S,
    PI_SESSION_IDLE_HOURS,
    PI_SESSION_MAX_HOURS,
)
from fireteam_link.storage import transaction

IDLE_MS = PI_SESSION_IDLE_HOURS * 3_600_000
MAX_MS = PI_SESSION_MAX_HOURS * 3_600_000


@dataclass(frozen=True)
class Credential:
    salt: bytes
    digest: bytes

    @classmethod
    def create(cls, passphrase: str) -> "Credential":
        salt = secrets.token_bytes(16)
        return cls(salt, cls.derive(passphrase, salt))

    @staticmethod
    def derive(passphrase: str, salt: bytes) -> bytes:
        return hashlib.scrypt(passphrase.encode(), salt=salt, n=16384, r=8, p=1, dklen=32)

    def verify(self, passphrase: str) -> bool:
        return hmac.compare_digest(self.digest, self.derive(passphrase, self.salt))

    @classmethod
    def load(cls, path: Path) -> "Credential":
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise ValueError("operator credential file must have mode 0600")
        data = tomllib.loads(path.read_text())["operator"]
        if tuple(data.get(k) for k in ("scrypt_n", "scrypt_r", "scrypt_p")) != (16384, 8, 1):
            raise ValueError("unsupported scrypt parameters")
        salt = base64.b64decode(data["salt"], validate=True)
        digest = base64.b64decode(data["digest"], validate=True)
        if len(salt) != 16 or len(digest) != 32:
            raise ValueError("invalid salt or digest length")
        return cls(salt, digest)

    def toml(self) -> str:
        return (
            "[operator]\nscrypt_n = 16384\nscrypt_r = 8\nscrypt_p = 1\n"
            f'salt = "{base64.b64encode(self.salt).decode()}"\n'
            f'digest = "{base64.b64encode(self.digest).decode()}"\n'
        )


@dataclass
class Failure:
    times: list[int] = field(default_factory=list)
    strikes: int = 0
    until_ms: int = 0


class LoginThrottle:
    def __init__(self) -> None:
        self.failures: dict[str, Failure] = {}

    def remaining(self, address: str, now: int) -> int:
        failure = self.failures.get(address)
        return max(0, (failure.until_ms - now + 999) // 1000) if failure else 0

    def fail(self, address: str, now: int) -> int:
        failure = self.failures.setdefault(address, Failure())
        failure.times = [t for t in failure.times if t > now - PI_LOGIN_FAILURE_WINDOW_S * 1000]
        failure.times.append(now)
        if len(failure.times) >= PI_LOGIN_FAILURES_ALLOWED:
            delay = min(
                PI_LOGIN_LOCKOUT_INITIAL_S * 2 ** min(failure.strikes, 4), PI_LOGIN_LOCKOUT_MAX_S
            )
            failure.strikes += 1
            failure.until_ms = now + delay * 1000
            failure.times.clear()
            return int(delay)
        return 0

    def success(self, address: str) -> None:
        self.failures.pop(address, None)


def token_hash(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


def new_session(db: sqlite3.Connection, now: int, address: str) -> str:
    token = secrets.token_urlsafe(32)
    with transaction(db):
        db.execute("DELETE FROM sessions")
        db.execute(
            "INSERT INTO sessions VALUES (?, ?, ?, ?, ?)",
            (token_hash(token), now, now, now + MAX_MS, address),
        )
    return token


def session(
    db: sqlite3.Connection, token: str | None, now: int, touch: bool = True
) -> dict[str, Any] | None:
    if token is None or len(token) != 43:
        return None
    row = db.execute("SELECT * FROM sessions WHERE token_hash = ?", (token_hash(token),)).fetchone()
    if row is None or now >= row["expires_at_ms"] or now >= row["last_used_at_ms"] + IDLE_MS:
        return None
    if touch and now > row["last_used_at_ms"]:
        db.execute(
            "UPDATE sessions SET last_used_at_ms = ? WHERE token_hash = ?", (now, token_hash(token))
        )
    return {
        "created_at_ms": row["created_at_ms"],
        "expires_at_ms": row["expires_at_ms"],
        "idle_expires_at_ms": min(
            row["expires_at_ms"], (now if touch else row["last_used_at_ms"]) + IDLE_MS
        ),
    }
