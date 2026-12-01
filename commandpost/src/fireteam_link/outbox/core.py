"""Durable command deliveries for the course demo (decisions 0005, 0011, 0015).

SQLite owns the schedule. An attempt is committed before its MQTT request is published.
A crash in that gap consumes an attempt; recovery waits for the next scheduled attempt
rather than replaying a possibly transmitted request. The tracker deduplicates logical
commands by cmd_id even when MQTT or radio delivery is repeated.
"""

import json
import logging
import re
import secrets
import sqlite3
from collections.abc import Callable

from fireteam_link.bus import Bus, Message
from fireteam_link.bus.base import Payload
from fireteam_link.bus.topics import (
    DOWN_COMMAND,
    DOWN_RESULT,
    NOTIFY_COMMIT,
    RPC_OUTBOX_SUBMIT,
    RPC_REPLY_API,
    UP_COMMAND_ACK,
)
from fireteam_link.protocol.constants import COMMAND_MAX_ATTEMPTS, COMMAND_STAGGER_MS
from fireteam_link.protocol.ids import CMD_ID_MAX, CMD_ID_WARN_REMAINING
from fireteam_link.protocol.timing import command_wait_ms
from fireteam_link.storage import now_ms, record_change, transaction

log = logging.getLogger(__name__)
_CLIENT_REF = re.compile(r"[A-Za-z0-9_-]{16,64}")
_REQUEST_ID = re.compile(r"[a-z0-9-]{1,64}")
_DELIVERY_FIELDS = (
    "delivery_id",
    "dev_id",
    "key_ver",
    "cmd_id",
    "status",
    "attempts",
    "next_attempt_at_ms",
    "acked_at_ms",
    "ack_result",
)


def _integer(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _submission(client_ref: object, text: object, recipients: object) -> str | list[int]:
    if not isinstance(client_ref, str) or _CLIENT_REF.fullmatch(client_ref) is None:
        raise ValueError("client_ref must be 16 to 64 letters, digits, underscores or hyphens")
    if (
        not isinstance(text, str)
        or not 1 <= len(text) <= 48
        or any(not 32 <= ord(c) <= 126 for c in text)
    ):
        raise ValueError("text must contain 1 to 48 printable ASCII characters")
    if recipients == "all":
        return "all"
    if not isinstance(recipients, list) or not 1 <= len(recipients) <= 253:
        raise ValueError("recipients must be 'all' or a nonempty list of tracker IDs")
    if any(not _integer(d, 1, 253) for d in recipients) or len(set(recipients)) != len(recipients):
        raise ValueError("recipients must contain unique tracker IDs from 1 to 253")
    return sorted(recipients)


class Outbox:
    """Single-writer engine. Callbacks and tick must run on the same worker thread."""

    def __init__(
        self,
        db: sqlite3.Connection,
        bus: Bus,
        clock: Callable[[], int] = now_ms,
        random_word: Callable[[], int] = lambda: secrets.randbits(32),
    ) -> None:
        self.db, self.bus, self.clock, self.random_word = db, bus, clock, random_word

    def submit(self, client_ref: str, text: str, recipients: str | list[int]) -> Payload:
        """Atomically create every delivery, or return a conflict/rejection without writes."""
        recipients = _submission(client_ref, text, recipients)
        now = self.clock()
        warnings: list[tuple[int, int]] = []
        with transaction(self.db):
            existing = self.db.execute(
                "SELECT * FROM messages WHERE client_ref = ?", (client_ref,)
            ).fetchone()
            if existing is not None:
                if existing["text"] != text or json.loads(existing["recipients"]) != recipients:
                    return {
                        "schema": RPC_REPLY_API.schema,
                        "outcome": "conflict",
                        "client_ref": client_ref,
                        "detail": "client_ref already has a different body",
                    }
                return self._reply(int(existing["message_id"]), "replayed")
            devices = {int(r["dev_id"]): r for r in self.db.execute("SELECT * FROM devices")}
            targets = (
                sorted(d for d, row in devices.items() if row["enabled"])
                if isinstance(recipients, str)
                else recipients
            )
            if not targets:
                return self._rejected("no_enabled_recipients", "No enabled trackers")
            allocated: list[tuple[int, int, int]] = []
            for dev in targets:
                row = devices.get(dev)
                if row is None:
                    return self._rejected("unknown_recipient", f"Unknown tracker {dev}")
                if not row["enabled"]:
                    return self._rejected("disabled_recipient", f"Tracker {dev} is disabled")
                key_ver = int(row["key_ver"])
                ids = self.db.execute(
                    "SELECT next_cmd_id FROM cmd_ids WHERE dev_id = ? AND key_ver = ?",
                    (dev, key_ver),
                ).fetchone()
                cmd_id = int(ids[0]) if ids else 1
                if cmd_id > CMD_ID_MAX:
                    return self._rejected(
                        "cmd_id_exhausted", f"Tracker {dev} needs a new key version"
                    )
                allocated.append((dev, key_ver, cmd_id))
            message_id = int(
                self.db.execute(
                    "INSERT INTO messages (client_ref, text, recipients, created_at_ms) "
                    "VALUES (?, ?, ?, ?) RETURNING message_id",
                    (client_ref, text, json.dumps(recipients), now),
                ).fetchone()[0]
            )
            for index, (dev, key_ver, cmd_id) in enumerate(allocated):
                self.db.execute(
                    "INSERT INTO cmd_ids (dev_id, key_ver, next_cmd_id) VALUES (?, ?, ?) "
                    "ON CONFLICT (dev_id, key_ver) DO UPDATE SET "
                    "next_cmd_id = excluded.next_cmd_id",
                    (dev, key_ver, cmd_id + 1),
                )
                if CMD_ID_MAX - cmd_id < CMD_ID_WARN_REMAINING:
                    warnings.append((dev, key_ver))
                delivery_id = int(
                    self.db.execute(
                        "INSERT INTO deliveries (message_id, dev_id, key_ver, cmd_id, status, "
                        "next_attempt_at_ms) VALUES (?, ?, ?, ?, 'pending', ?) "
                        "RETURNING delivery_id",
                        (message_id, dev, key_ver, cmd_id, now + index * COMMAND_STAGGER_MS),
                    ).fetchone()[0]
                )
                self._delivery_change(delivery_id, now)
            self._message_change(message_id, now)
            reply = self._reply(message_id, "created")
        self._notify()
        for dev, key_ver in warnings:
            log.warning(
                "tracker %d key version %d has fewer than %d command IDs left",
                dev,
                key_ver,
                CMD_ID_WARN_REMAINING,
            )
        return reply

    @staticmethod
    def _rejected(reason: str, detail: str) -> Payload:
        return {
            "schema": RPC_REPLY_API.schema,
            "outcome": "rejected",
            "reason": reason,
            "detail": detail,
        }

    def on_submit(self, message: Message) -> None:
        p = message.payload
        if (
            message.topic != RPC_OUTBOX_SUBMIT.topic()
            or p.get("schema") != RPC_OUTBOX_SUBMIT.schema
            or message.response_topic != RPC_REPLY_API.topic()
            or not message.correlation
        ):
            log.warning("dropping submission with invalid RPC routing")
            return
        try:
            if set(p) != {"schema", "client_ref", "text", "recipients"}:
                raise ValueError("invalid submission fields")
            reply = self.submit(p["client_ref"], p["text"], p["recipients"])
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("dropping invalid submission: %s", exc)
            return
        self.bus.publish(RPC_REPLY_API, reply, correlation=message.correlation)

    def tick(self) -> None:
        """Dispatch each currently due delivery once, rechecking it immediately before sending."""
        now = self.clock()
        due = self.db.execute(
            "SELECT delivery_id FROM deliveries WHERE status IN ('pending', 'sent') "
            "AND next_attempt_at_ms <= ? ORDER BY next_attempt_at_ms, delivery_id",
            (now,),
        ).fetchall()
        for row in due:
            self.send_due(int(row[0]))

    def send_due(self, delivery_id: int) -> None:
        """An ACK processed after selecting due work cancels it here before any attempt is taken."""
        now = self.clock()
        request: Payload | None = None
        with transaction(self.db):
            row = self.db.execute(
                "SELECT d.*, m.text, v.enabled, v.key_ver AS current_key_ver FROM deliveries d "
                "JOIN messages m USING (message_id) JOIN devices v USING (dev_id) "
                "WHERE delivery_id = ?",
                (delivery_id,),
            ).fetchone()
            if (
                row is None
                or row["status"] not in ("pending", "sent")
                or row["next_attempt_at_ms"] is None
                or row["next_attempt_at_ms"] > now
            ):
                return
            if (
                row["attempts"] >= COMMAND_MAX_ATTEMPTS
                or not row["enabled"]
                or row["key_ver"] != row["current_key_ver"]
            ):
                self.db.execute(
                    "UPDATE deliveries SET status = 'unconfirmed', next_attempt_at_ms = NULL "
                    "WHERE delivery_id = ?",
                    (delivery_id,),
                )
            else:
                attempt = int(row["attempts"]) + 1
                # The last attempt also gets an ACK window: the capped retry wait (decision 0043).
                wait = command_wait_ms(min(attempt, COMMAND_MAX_ATTEMPTS - 1), self.random_word())
                assert wait is not None
                request_id = f"delivery-{delivery_id}-attempt-{attempt}"
                self.db.execute(
                    "INSERT INTO delivery_attempts "
                    "(delivery_id, attempt, request_id, requested_at_ms) "
                    "VALUES (?, ?, ?, ?)",
                    (delivery_id, attempt, request_id, now),
                )
                self.db.execute(
                    "UPDATE deliveries SET attempts = ?, next_attempt_at_ms = ? "
                    "WHERE delivery_id = ?",
                    (attempt, now + wait, delivery_id),
                )
                request = {
                    "schema": DOWN_COMMAND.schema,
                    "request_id": request_id,
                    "delivery_id": delivery_id,
                    "attempt": attempt,
                    "dev_id": int(row["dev_id"]),
                    "key_ver": int(row["key_ver"]),
                    "cmd_id": int(row["cmd_id"]),
                    "text": row["text"],
                }
            self._delivery_change(delivery_id, now)
            self._message_change(int(row["message_id"]), now)
        self._notify()
        if request is not None:
            current = self.db.execute(
                "SELECT status FROM deliveries WHERE delivery_id = ?", (delivery_id,)
            ).fetchone()
            if current[0] not in ("pending", "sent"):
                return
            try:
                self.bus.publish(DOWN_COMMAND, request, dev=request["dev_id"])
            except Exception:
                log.exception(
                    "command publish failed; the next persisted attempt remains scheduled"
                )

    def on_ack(self, message: Message) -> None:
        p = message.payload
        body = p.get("body")
        if (
            p.get("schema") != UP_COMMAND_ACK.schema
            or p.get("type") != "COMMAND_ACK"
            or not self._target(message, UP_COMMAND_ACK.topic)
            or not _integer(p.get("counter"), 1, 0xFFFFFFFF)
            or p.get("msg_key") != f"{p.get('dev_id')}:{p.get('key_ver')}:{p.get('counter')}"
            or not _integer(p.get("received_at_ms"), 0, 2**53 - 1)
            or not isinstance(body, dict)
            or not _integer(body.get("cmd_id"), 1, CMD_ID_MAX)
            or not _integer(body.get("result"), 0, 1)
        ):
            log.warning("dropping malformed command acknowledgment")
            return
        with transaction(self.db):
            row = self.db.execute(
                "SELECT d.* FROM deliveries d JOIN devices v USING (dev_id) "
                "WHERE d.dev_id = ? AND d.key_ver = ? AND d.cmd_id = ? AND d.attempts > 0 "
                "AND v.enabled = 1 AND v.key_ver = d.key_ver AND d.status != 'acknowledged'",
                (p["dev_id"], p["key_ver"], body["cmd_id"]),
            ).fetchone()
            if row is None:
                return
            self.db.execute(
                "UPDATE deliveries SET status = 'acknowledged', next_attempt_at_ms = NULL, "
                "acked_at_ms = ?, ack_result = ? WHERE delivery_id = ?",
                (p["received_at_ms"], body["result"], row["delivery_id"]),
            )
            now = self.clock()
            self._delivery_change(int(row["delivery_id"]), now)
            self._message_change(int(row["message_id"]), now)
        self._notify()

    @staticmethod
    def _target(message: Message, topic: Callable[..., str]) -> bool:
        p = message.payload
        return (
            _integer(p.get("dev_id"), 1, 253)
            and _integer(p.get("key_ver"), 0, 65535)
            and message.topic == topic(dev=p["dev_id"])
        )

    def on_result(self, message: Message) -> None:
        p = message.payload
        if not self._valid_result(message):
            log.warning("dropping malformed downlink result")
            return
        changed = False
        with transaction(self.db):
            row = self.db.execute(
                "SELECT a.attempt_id, d.message_id, d.status FROM delivery_attempts a "
                "JOIN deliveries d USING (delivery_id) WHERE a.request_id = ? "
                "AND a.delivery_id = ? AND a.attempt = ? AND d.dev_id = ? "
                "AND d.key_ver = ? AND d.cmd_id = ? AND a.completed_at_ms IS NULL",
                tuple(
                    p[k]
                    for k in ("request_id", "delivery_id", "attempt", "dev_id", "key_ver", "cmd_id")
                ),
            ).fetchone()
            if row is None:
                return
            self.db.execute(
                "UPDATE delivery_attempts SET outcome = ?, downlink_counter = ?, tx_status = ?, "
                "airtime_ms = ?, completed_at_ms = ? WHERE attempt_id = ?",
                (
                    p["outcome"],
                    p["counter"],
                    p["tx_status"],
                    p["airtime_ms"],
                    p["completed_at_ms"],
                    row["attempt_id"],
                ),
            )
            if p["outcome"] == "sent" and row["status"] == "pending":
                self.db.execute(
                    "UPDATE deliveries SET status = 'sent' WHERE delivery_id = ?",
                    (p["delivery_id"],),
                )
                self._delivery_change(p["delivery_id"], self.clock())
                self._message_change(int(row["message_id"]), self.clock())
                changed = True
        if changed:
            self._notify()

    def _valid_result(self, message: Message) -> bool:
        p = message.payload
        if p.get("schema") != DOWN_RESULT.schema or not self._target(message, DOWN_RESULT.topic):
            return False
        if (
            not isinstance(p.get("request_id"), str)
            or _REQUEST_ID.fullmatch(p["request_id"]) is None
            or not _integer(p.get("delivery_id"), 1, 2**63 - 1)
            or not _integer(p.get("attempt"), 1, COMMAND_MAX_ATTEMPTS)
            or not _integer(p.get("cmd_id"), 1, CMD_ID_MAX)
            or not _integer(p.get("completed_at_ms"), 0, 2**53 - 1)
            or not {"counter", "tx_status", "airtime_ms"} <= p.keys()
        ):
            return False
        counter, status, airtime = p["counter"], p["tx_status"], p["airtime_ms"]
        if (
            (counter is not None and not _integer(counter, 1, 0xFFFFFFFF))
            or (status is not None and not _integer(status, 0, 4))
            or (airtime is not None and not _integer(airtime, 0, 65535))
        ):
            return False
        match p.get("outcome"):
            case "sent":
                return counter is not None and status == 0 and airtime is not None
            case "failed":
                return bool(status != 0)
            case "refused":
                return counter is None and status is None and airtime is None
            case _:
                return False

    def _delivery(self, row: sqlite3.Row) -> Payload:
        return {k: row[k] for k in _DELIVERY_FIELDS}

    def _message(self, message_id: int) -> Payload:
        row = self.db.execute(
            "SELECT * FROM messages WHERE message_id = ?", (message_id,)
        ).fetchone()
        assert row is not None
        return {
            "message_id": message_id,
            "client_ref": row["client_ref"],
            "text": row["text"],
            "recipients": json.loads(row["recipients"]),
            "created_at_ms": row["created_at_ms"],
        }

    def _deliveries(self, message_id: int) -> list[Payload]:
        return [
            self._delivery(r)
            for r in self.db.execute(
                "SELECT * FROM deliveries WHERE message_id = ? ORDER BY dev_id", (message_id,)
            )
        ]

    def _reply(self, message_id: int, outcome: str) -> Payload:
        return {
            "schema": RPC_REPLY_API.schema,
            "outcome": outcome,
            "seq": self._seq(),
            "message": self._message(message_id),
            "deliveries": self._deliveries(message_id),
        }

    def _delivery_change(self, delivery_id: int, now: int) -> None:
        row = self.db.execute(
            "SELECT * FROM deliveries WHERE delivery_id = ?", (delivery_id,)
        ).fetchone()
        assert row is not None
        record_change(self.db, "delivery", str(delivery_id), "upsert", self._delivery(row), now)

    def _message_change(self, message_id: int, now: int) -> None:
        record_change(
            self.db,
            "message",
            str(message_id),
            "upsert",
            {**self._message(message_id), "deliveries": self._deliveries(message_id)},
            now,
        )

    def _seq(self) -> int:
        return int(self.db.execute("SELECT coalesce(max(seq), 0) FROM changes").fetchone()[0])

    def _notify(self) -> None:
        try:
            self.bus.publish(
                NOTIFY_COMMIT,
                {"schema": NOTIFY_COMMIT.schema, "service": "outbox", "seq": self._seq()},
            )
        except Exception:
            # Commit notifications are hints. A missed hint cannot undo durable delivery work.
            log.exception("outbox commit notification failed")
