"""API failure boundaries: rollback, broker outages, malformed replies and startup guards."""

import dataclasses
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from fireteam_link.api.app import Runtime, create_app
from fireteam_link.api.core import ApiStore
from fireteam_link.bus import Message
from fireteam_link.bus.topics import NOTIFY_GEOFENCES, RPC_OUTBOX_SUBMIT, RPC_REPLY_API, SVC_ONLINE
from fireteam_link.storage import SchemaVersionError, record_change, transaction
from tests.api.conftest import HEADERS, ORIGIN, Rig, validate
from tests.api.test_http import FENCE, MESSAGE
from tests.api.test_live import receive

pytestmark = [pytest.mark.phase8]


@pytest.mark.req("P8-R04")
def test_transaction_failure_returns_problem_without_notification_or_partial_fence(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.login()

    def failed_fence(store: ApiStore, *_args: object) -> Any:
        with transaction(store.db):
            store.db.execute(
                "INSERT INTO geofences (name, polygon, created_at_ms, updated_at_ms) "
                "VALUES ('test', '{}', 0, 0)"
            )
            raise sqlite3.OperationalError("simulated storage failure")

    monkeypatch.setattr(ApiStore, "fence", failed_fence)
    response = rig.client.post("/api/v1/geofences", json=FENCE, headers=HEADERS)
    assert response.status_code == 500
    validate("Problem", response.json())
    assert rig.client.get("/api/v1/snapshot").json()["geofences"] == []
    assert rig.broker.on(NOTIFY_GEOFENCES.filter) == []


@pytest.mark.req("P8-R04")
def test_broker_failure_does_not_undo_committed_geofence_but_submission_is_unknown(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.login()
    bus = rig.app.state.runtime.bus

    def publish(*_args: object, **_kwargs: object) -> None:
        raise OSError("broker unavailable")

    monkeypatch.setattr(bus, "publish", publish)
    assert rig.client.post("/api/v1/geofences", json=FENCE, headers=HEADERS).status_code == 201
    assert len(rig.client.get("/api/v1/snapshot").json()["geofences"]) == 1
    response = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS)
    assert response.status_code == 503
    assert rig.app.state.runtime.pending == {}


@pytest.mark.req("P8-R04")
@pytest.mark.parametrize("matching_reference", [False, True])
def test_malformed_rpc_replies_cannot_confirm_a_submission(
    rig: Rig, matching_reference: bool
) -> None:
    rig.login()
    rig.broker._subs = [s for s in rig.broker._subs if s[1] != RPC_OUTBOX_SUBMIT.filter]

    def invalid(message: Message) -> None:
        rig.broker.client("outbox").publish(
            RPC_REPLY_API,
            {
                "schema": RPC_REPLY_API.schema,
                "outcome": "created",
                "message": {"client_ref": MESSAGE["client_ref"] if matching_reference else "wrong"},
                "deliveries": [],
                "seq": 1,
            },
            correlation=message.correlation,
        )

    rig.broker.client("outbox").subscribe(RPC_OUTBOX_SUBMIT, invalid)
    assert rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS).status_code == 503
    assert rig.app.state.runtime.pending == {}


@pytest.mark.req("P8-R03")
def test_presence_and_nullable_state_display_shapes_are_valid(rig: Rig) -> None:
    rig.login()
    rig.broker.client("state").publish(
        SVC_ONLINE,
        {"schema": SVC_ONLINE.schema, "service": "state", "online": True},
        service="state",
    )
    assert rig.client.get("/api/v1/health").json()["services"]["state"] is True
    rt = rig.app.state.runtime
    rt.online(
        Message(
            SVC_ONLINE.topic(service="state"),
            {"schema": SVC_ONLINE.schema, "service": [], "online": True},
            1,
            False,
        )
    )
    db = rig.owner("state")
    db.execute("INSERT INTO trackers (dev_id, key_ver) VALUES (1, 3)")
    db.execute(
        "INSERT INTO alerts (kind, dev_id, raised_at_ms) VALUES ('comms_loss', 1, ?)",
        (rig.clock(),),
    )
    db.close()
    snapshot = rig.client.get("/api/v1/snapshot").json()
    validate("Snapshot", snapshot)
    assert snapshot["trackers"][0]["fix"] is None
    assert snapshot["trackers"][0]["battery_v"] is None
    assert len(snapshot["alerts"]["active"]) == 1
    assert len(snapshot["alerts"]["recent"]) == 1
    assert rig.client.get("/api/v1/not-a-route").status_code == 404


@pytest.mark.req("P8-R02")
def test_unmigrated_database_fails_before_serving_requests(rig: Rig) -> None:
    config = dataclasses.replace(rig.app.state.runtime.config, db=rig.path.parent / "empty.db")
    with (
        pytest.raises(SchemaVersionError),
        TestClient(create_app(config, rig.broker.client("api"))),
    ):
        pass


@pytest.mark.req("P8-R05")
def test_gap_within_retained_change_rows_requires_resync(rig: Rig) -> None:
    db = rig.owner("state")
    for _ in range(3):
        with transaction(db):
            record_change(db, "tracker", "1", "delete", {"dev_id": 1}, rig.clock())
    api = rig.owner("api")
    api.execute("DELETE FROM changes WHERE seq = 2")
    assert ApiStore(api, rig.clock).changes(1) == ("after_seq_expired", [], 3)
    db.close()
    api.close()


@pytest.mark.req("P8-R05")
@pytest.mark.parametrize("invalid_json", [False, True])
def test_invalid_or_repeated_live_subscriptions_close_cleanly(rig: Rig, invalid_json: bool) -> None:
    rig.login()
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        if invalid_json:
            ws.send_text("not-json")
        else:
            ws.send_json({"type": "subscribe", "after_seq": 0})
            receive(ws, "health")
            ws.send_json({"type": "subscribe", "after_seq": 0})
        with pytest.raises(WebSocketDisconnect) as closed:
            receive(ws, "change")
        assert closed.value.code == 1008


@pytest.mark.req("P8-R07")
def test_unmatched_rpc_replies_and_unsupported_history_are_ignored(rig: Rig) -> None:
    runtime: Runtime = rig.app.state.runtime
    runtime.reply(Message(RPC_REPLY_API.topic(), {"schema": RPC_REPLY_API.schema}, 1, False))
    db = rig.owner("api")
    with pytest.raises(ValueError, match="unsupported"):
        ApiStore(db).page("sessions", None, 1)
    db.close()


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0013")
def test_message_response_reads_sqlite_instead_of_forwarding_bus_data(
    rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    rig.login()
    bus = rig.outbox.bus
    original = bus.publish

    def corrupted(spec: Any, payload: Any, **kwargs: Any) -> None:
        if spec == RPC_REPLY_API:
            payload = {**payload, "message": {**payload["message"], "text": "Incorrect bus view"}}
        original(spec, payload, **kwargs)

    monkeypatch.setattr(bus, "publish", corrupted)
    response = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS)
    assert response.status_code == 201
    assert response.json()["message"]["text"] == MESSAGE["text"]
