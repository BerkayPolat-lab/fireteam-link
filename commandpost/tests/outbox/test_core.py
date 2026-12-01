"""Phase 7 rules using only a fake clock, an ACL bus double, and temporary SQLite."""

import dataclasses
import json
import logging
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest

from fireteam_link.bus.base import Message, message_for
from fireteam_link.bus.topics import DOWN_COMMAND, NOTIFY_COMMIT, RPC_OUTBOX_SUBMIT, RPC_REPLY_API
from fireteam_link.outbox.core import Outbox
from fireteam_link.protocol.constants import COMMAND_WAITS_MS
from fireteam_link.storage import connect, transaction
from tests.ingest.conftest import assert_valid
from tests.outbox.conftest import Rig

pytestmark = [pytest.mark.phase7]


@pytest.mark.req("P7-R01")
@pytest.mark.decision("0015")
def test_submit_expands_recipients_atomically_and_spaces_initial_sends(rig: Rig) -> None:
    reply = rig.submit()
    assert reply["outcome"] == "created"
    assert [r["dev_id"] for r in rig.rows("deliveries")] == [1, 2, 3]
    assert [r["next_attempt_at_ms"] - rig.clock() for r in rig.rows("deliveries")] == [0, 300, 600]
    assert all(r["cmd_id"] == 1 and r["status"] == "pending" for r in rig.rows("deliveries"))
    rig.box.tick()
    assert [m.payload["dev_id"] for m in rig.broker.on(DOWN_COMMAND.filter)] == [1]
    rig.next()
    rig.next()
    assert [m.payload["dev_id"] for m in rig.broker.on(DOWN_COMMAND.filter)] == [1, 2, 3]
    for m in rig.broker.published:
        assert_valid(m)
    assert_valid(message_for(RPC_REPLY_API, reply, None, None))


@pytest.mark.req("P7-R01")
@pytest.mark.parametrize(
    ("recipients", "reason"), [([1, 5], "unknown_recipient"), ([1, 4], "disabled_recipient")]
)
def test_recipient_rejection_leaves_no_partial_records(
    rig: Rig, recipients: list[int], reason: str
) -> None:
    before = rig.snapshot()
    assert rig.submit(recipients)["reason"] == reason
    assert rig.snapshot() == before


@pytest.mark.req("P7-R01")
def test_all_with_no_enabled_devices_is_rejected(rig: Rig) -> None:
    db = connect(rig.path, "ingest")
    db.execute("UPDATE devices SET enabled = 0")
    db.close()
    assert rig.submit()["reason"] == "no_enabled_recipients"
    assert rig.rows("messages") == []


@pytest.mark.req("P7-R01")
@pytest.mark.parametrize("recipients", [[], [0], [254], [1, 1], [True], [1.0], None, "everyone"])
def test_invalid_recipient_shapes_are_rejected(rig: Rig, recipients: Any) -> None:
    with pytest.raises(ValueError, match="recipients"):
        rig.submit(recipients)
    assert rig.rows("messages") == []


@pytest.mark.req("P7-R01")
@pytest.mark.parametrize("text", ["", "a" * 49, "Hi\n", "café", "\x00", 5])
def test_message_text_is_strict_printable_ascii(rig: Rig, text: Any) -> None:
    with pytest.raises(ValueError, match="text"):
        rig.box.submit("course-message-0001", text, [1])


@pytest.mark.req("P7-R01")
@pytest.mark.decision("0016")
def test_submission_idempotency_survives_progress_restart_and_membership_edits(rig: Rig) -> None:
    first = rig.submit()
    rig.box.tick()
    rig.box.on_ack(rig.ack())
    rig.restart()
    db = connect(rig.path, "ingest")
    db.execute("UPDATE devices SET enabled = 0 WHERE dev_id = 2")
    db.close()
    before = rig.snapshot()
    replay = rig.submit()
    assert replay["outcome"] == "replayed"
    assert replay["message"] == first["message"]
    assert replay["deliveries"][0]["status"] == "acknowledged"
    assert rig.snapshot() == before
    assert rig.box.submit("course-message-0001", "different", "all")["outcome"] == "conflict"
    assert rig.submit([1])["outcome"] == "conflict"
    assert rig.snapshot() == before


@pytest.mark.req("P7-R01")
def test_rpc_validates_routing_and_preserves_correlation(rig: Rig) -> None:
    p = {
        "schema": RPC_OUTBOX_SUBMIT.schema,
        "client_ref": "course-message-0001",
        "text": "Hello",
        "recipients": [1],
    }
    m = message_for(RPC_OUTBOX_SUBMIT, p, RPC_REPLY_API.topic(), b"course-request")
    rig.box.on_submit(dataclasses.replace(m, response_topic="untrusted/topic"))
    rig.box.on_submit(dataclasses.replace(m, correlation=None))
    rig.box.on_submit(dataclasses.replace(m, payload={**p, "text": ""}))
    assert rig.rows("messages") == []
    rig.box.on_submit(m)
    rig.box.on_submit(m)
    replies = rig.broker.on(RPC_REPLY_API.filter)
    assert [r.payload["outcome"] for r in replies] == ["created", "replayed"]
    assert all(r.correlation == b"course-request" for r in replies)
    for reply in replies:
        assert_valid(reply)


@pytest.mark.req("P7-R01")
@pytest.mark.decision("0011")
def test_ids_are_per_recipient_and_version_warn_before_exhaustion_and_never_wrap(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    rig.db.execute("INSERT INTO cmd_ids VALUES (1, 3, 65535)")
    with caplog.at_level(logging.WARNING):
        rig.submit([1])
    assert "fewer than 1024" in caplog.text
    assert rig.rows("deliveries")[0]["cmd_id"] == 65535
    before = rig.snapshot()
    assert rig.submit([1, 2], "course-message-0002")["reason"] == "cmd_id_exhausted"
    assert rig.snapshot() == before
    db = connect(rig.path, "ingest")
    db.execute("UPDATE devices SET key_ver = 4 WHERE dev_id = 1")
    db.close()
    reply = rig.submit([1, 2], "course-message-0002")
    assert [(d["key_ver"], d["cmd_id"]) for d in reply["deliveries"]] == [(4, 1), (3, 1)]


@pytest.mark.req("P7-R02")
@pytest.mark.decision("0005")
@pytest.mark.parametrize(("word", "scale"), [(0, 0.8), (2**31, 1.0), (2**32 - 1, 1.2)])
def test_attempt_times_follow_backoff_and_jitter_bounds(rig: Rig, word: int, scale: float) -> None:
    rig.box = Outbox(rig.db, rig.broker.client("outbox"), rig.clock, lambda: word)
    rig.submit([1])
    start = rig.clock()
    expected_times = [start]
    for wait in COMMAND_WAITS_MS:
        expected_times.append(expected_times[-1] + int(wait * scale))
    for index, when in enumerate(expected_times):
        rig.clock.now = when - 1
        rig.box.tick()
        assert len(rig.rows("delivery_attempts")) == index
        rig.clock.now = when
        rig.box.tick()
        assert len(rig.rows("delivery_attempts")) == index + 1
        rig.box.tick()
        assert len(rig.rows("delivery_attempts")) == index + 1
    assert [a["requested_at_ms"] for a in rig.rows("delivery_attempts")] == expected_times
    requests = rig.broker.on(DOWN_COMMAND.filter)
    assert len({r.payload["request_id"] for r in requests}) == 8
    assert {r.payload["cmd_id"] for r in requests} == {1}


@pytest.mark.req("P7-R03")
@pytest.mark.decision("0011")
@pytest.mark.parametrize("field", ["tracker", "id", "version", "topic", "malformed", "boolean"])
def test_only_matching_authenticated_ack_changes_delivery(rig: Rig, field: str) -> None:
    rig.submit([1])
    rig.box.tick()
    ack = rig.ack(
        dev=2 if field == "tracker" else 1,
        key_ver=2 if field == "version" else 3,
        cmd_id=2 if field == "id" else 1,
    )
    if field == "topic":
        ack = dataclasses.replace(ack, topic=UP_ACK_OTHER)
    if field == "malformed":
        ack = dataclasses.replace(ack, payload={**ack.payload, "body": {}})
    if field == "boolean":
        ack = dataclasses.replace(
            ack, payload={**ack.payload, "body": {"cmd_id": True, "result": 0}}
        )
    before = rig.snapshot()
    rig.box.on_ack(ack)
    assert rig.snapshot() == before


UP_ACK_OTHER = "fl/v1/up/command-ack/2"


@pytest.mark.req("P7-R03")
@pytest.mark.req("P7-R04")
@pytest.mark.parametrize("result", [0, 1])
def test_ack_cancels_selected_send_and_duplicate_ack_has_no_effect(rig: Rig, result: int) -> None:
    rig.submit([1])
    rig.box.tick()
    selected = rig.rows("deliveries")[0]["delivery_id"]
    rig.clock.now += 3000
    rig.box.on_ack(rig.ack(result=result))
    before = rig.snapshot()
    rig.box.send_due(selected)
    rig.box.on_ack(rig.ack(result=result))
    rig.box.tick()
    assert rig.snapshot() == before
    assert len(rig.broker.on(DOWN_COMMAND.filter)) == 1
    assert rig.rows("deliveries")[0]["ack_result"] == result


@pytest.mark.req("P7-R04")
@pytest.mark.decision("0043")
def test_exhaustion_waits_for_last_ack_then_records_unconfirmed_once(rig: Rig) -> None:
    rig.submit([1])
    for _ in range(8):
        rig.next()
    row = rig.rows("deliveries")[0]
    assert row["status"] == "pending"
    assert row["attempts"] == 8
    rig.clock.now = row["next_attempt_at_ms"] - 1
    rig.box.tick()
    assert rig.rows("deliveries")[0]["status"] == "pending"
    rig.next()
    assert rig.rows("deliveries")[0]["status"] == "unconfirmed"
    before = rig.snapshot()
    rig.box.tick()
    rig.restart()
    rig.box.tick()
    assert rig.snapshot() == before
    states = [
        json.loads(c["data"])["status"] for c in rig.rows("changes") if c["entity"] == "delivery"
    ]
    assert states.count("unconfirmed") == 1
    # A later authenticated reply supplies positive evidence without another transmission.
    rig.box.on_ack(rig.ack())
    assert rig.rows("deliveries")[0]["status"] == "acknowledged"
    assert len(rig.broker.on(DOWN_COMMAND.filter)) == 8


@pytest.mark.req("P7-R04")
@pytest.mark.parametrize("change", ["disabled", "rotated"])
def test_device_changes_stop_pending_work_without_retargeting(rig: Rig, change: str) -> None:
    rig.submit([1])
    db = connect(rig.path, "ingest")
    db.execute("UPDATE devices SET " + ("enabled = 0" if change == "disabled" else "key_ver = 4"))
    db.close()
    rig.box.tick()
    assert rig.rows("deliveries")[0]["status"] == "unconfirmed"
    assert rig.broker.on(DOWN_COMMAND.filter) == []
    rig.box.on_ack(rig.ack())
    assert rig.rows("deliveries")[0]["status"] == "unconfirmed"


@pytest.mark.req("P7-R02")
@pytest.mark.parametrize(
    ("outcome", "status", "counter"),
    [("sent", 0, 1), ("failed", 2, 1), ("failed", None, None), ("refused", None, None)],
)
def test_attempt_results_are_correlated_and_idempotent(
    rig: Rig, outcome: str, status: int | None, counter: int | None
) -> None:
    rig.submit([1])
    rig.box.tick()
    m = rig.result(
        outcome, tx_status=status, counter=counter, airtime_ms=57 if status is not None else None
    )
    assert_valid(m)
    rig.box.on_result(dataclasses.replace(m, payload={**m.payload, "request_id": "wrong"}))
    assert rig.rows("delivery_attempts")[0]["outcome"] is None
    rig.box.on_result(m)
    before = rig.snapshot()
    rig.box.on_result(m)
    assert rig.snapshot() == before
    assert rig.rows("delivery_attempts")[0]["outcome"] == outcome
    assert rig.rows("deliveries")[0]["status"] == ("sent" if outcome == "sent" else "pending")
    rig.box.on_ack(rig.ack())
    # An out-of-order result cannot undo a tracker acknowledgment.
    assert rig.rows("deliveries")[0]["status"] == "acknowledged"


@pytest.mark.req("P7-R02")
@pytest.mark.parametrize(
    "changes",
    [
        {"tx_status": 5},
        {"counter": True},
        {"counter": None},
        {"airtime_ms": -1},
        {"outcome": "unknown"},
        {"outcome": "failed", "tx_status": 0},
        {"outcome": "refused"},
        {"request_id": "INVALID"},
        {"attempt": 9},
        {"cmd_id": 0},
        {"key_ver": -1},
        {"completed_at_ms": -1},
    ],
)
def test_malformed_results_are_ignored(rig: Rig, changes: dict[str, Any]) -> None:
    rig.submit([1])
    rig.box.tick()
    before = rig.snapshot()
    rig.box.on_result(rig.result(**changes))
    assert rig.snapshot() == before


@pytest.mark.req("P7-R05")
def test_restart_preserves_remaining_attempts_and_original_deadlines(rig: Rig) -> None:
    rig.submit([1, 2, 3])
    rig.box.tick()
    before = rig.snapshot()
    rig.restart()
    assert rig.snapshot() == before
    rig.box.tick()
    assert rig.snapshot() == before
    rig.next()
    assert [a["delivery_id"] for a in rig.rows("delivery_attempts")] == [1, 2]
    rig.clock.now += 1_000_000
    rig.restart()
    rig.box.tick()
    # An overdue restart sends one attempt per tracker, never a burst of all missed waits.
    assert [d["attempts"] for d in rig.rows("deliveries")] == [2, 2, 1]


@pytest.mark.req("P7-R05")
@pytest.mark.decision("0015")
def test_killed_transaction_restores_committed_state(rig: Rig) -> None:
    rig.submit([1])
    before = rig.snapshot()
    code = """
import os, sqlite3, sys
db = sqlite3.connect(sys.argv[1], isolation_level=None)
db.execute('BEGIN IMMEDIATE')
db.execute("UPDATE deliveries SET attempts = 7, status = 'unconfirmed'")
os._exit(9)
"""
    result = subprocess.run([sys.executable, "-c", code, str(rig.path)], check=False)
    assert result.returncode == 9
    rig.restart()
    assert rig.snapshot() == before


@pytest.mark.req("P7-R05")
@pytest.mark.decision("0043")
def test_crash_after_attempt_commit_does_not_republish_it(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.submit([1])

    def crash() -> None:
        raise SystemExit("simulated crash before publish")

    monkeypatch.setattr(rig.box, "_notify", crash)
    with pytest.raises(SystemExit, match="simulated crash"):
        rig.box.tick()
    assert rig.rows("delivery_attempts")[0]["attempt"] == 1
    assert rig.broker.on(DOWN_COMMAND.filter) == []
    rig.restart()
    rig.box.tick()
    assert rig.broker.on(DOWN_COMMAND.filter) == []
    rig.next()
    assert rig.broker.on(DOWN_COMMAND.filter)[0].payload["attempt"] == 2


@pytest.mark.req("P7-R01")
@pytest.mark.decision("0013")
def test_changes_and_notifications_are_committed_and_rollback_is_silent(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    observer = connect(rig.path, "api")
    seen: list[int] = []

    def committed(_message: Message) -> None:
        seen.append(int(observer.execute("SELECT count(*) FROM messages").fetchone()[0]))

    rig.broker.client("api").subscribe(NOTIFY_COMMIT, committed)
    rig.submit([1])
    assert seen == [1]
    before = rig.snapshot()

    def fail(*_args: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(rig.box, "_message_change", fail)
    with pytest.raises(sqlite3.OperationalError, match="disk full"):
        rig.submit([1], "course-message-0002")
    assert rig.snapshot() == before
    assert seen == [1]
    observer.close()


@pytest.mark.req("P7-R06")
def test_service_owner_cannot_modify_other_services_tables(rig: Rig) -> None:
    with pytest.raises(sqlite3.DatabaseError, match="authorized"), transaction(rig.db):
        rig.db.execute("UPDATE devices SET enabled = 0")


@pytest.mark.req("P7-R04")
def test_ack_after_attempt_commit_cancels_publication(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.submit([1])

    # Avoid recursive notification on the ACK's own commit.
    def ack_after_commit() -> None:
        monkeypatch.setattr(rig.box, "_notify", lambda: None)
        rig.box.on_ack(rig.ack())

    monkeypatch.setattr(rig.box, "_notify", ack_after_commit)
    rig.box.tick()
    assert rig.rows("deliveries")[0]["status"] == "acknowledged"
    assert rig.broker.on(DOWN_COMMAND.filter) == []


@pytest.mark.req("P7-R02")
def test_publish_failures_leave_durable_retry_and_do_not_starve_other_recipients(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.submit([1, 2])
    bus = rig.box.bus
    original = bus.publish

    def fail_command(spec: Any, payload: Any, **kwargs: Any) -> None:
        if spec in (DOWN_COMMAND, NOTIFY_COMMIT):
            raise OSError("broker unavailable")
        original(spec, payload, **kwargs)

    monkeypatch.setattr(bus, "publish", fail_command)
    rig.clock.now += 300
    rig.box.tick()
    assert [d["attempts"] for d in rig.rows("deliveries")] == [1, 1]
    assert len(rig.rows("delivery_attempts")) == 2
    monkeypatch.setattr(bus, "publish", original)
    rig.next()
    assert rig.broker.on(DOWN_COMMAND.filter)[0].payload["attempt"] == 2


@pytest.mark.req("P7-R01")
@pytest.mark.req("P7-R05")
def test_concurrent_submissions_and_schedulers_preserve_unique_ids(rig: Rig) -> None:
    def submit_and_send() -> str:
        db = connect(rig.path, "outbox")
        try:
            box = Outbox(db, rig.broker.client("outbox"), rig.clock)
            reply = box.submit("course-concurrent-0001", "Hello", [1])
            box.tick()
            return str(reply["outcome"])
        finally:
            db.close()

    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(workers.map(lambda _: submit_and_send(), range(2)))
    assert sorted(results) == ["created", "replayed"]
    assert len(rig.rows("messages")) == 1
    assert len(rig.rows("deliveries")) == 1
    assert len(rig.rows("delivery_attempts")) == 1
    assert len(rig.broker.on(DOWN_COMMAND.filter)) == 1


@pytest.mark.req("P7-R01")
def test_rpc_rejects_additional_fields(rig: Rig) -> None:
    p = {
        "schema": RPC_OUTBOX_SUBMIT.schema,
        "client_ref": "course-message-0001",
        "text": "Hello",
        "recipients": [1],
        "extra": True,
    }
    rig.box.on_submit(message_for(RPC_OUTBOX_SUBMIT, p, RPC_REPLY_API.topic(), b"extra"))
    assert rig.rows("messages") == []
