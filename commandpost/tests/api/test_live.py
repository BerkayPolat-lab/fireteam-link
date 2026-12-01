"""Real ASGI WebSockets over committed SQLite rows, including reconnects and retention."""

from typing import Any

import pytest
from starlette.testclient import WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from fireteam_link.bus.topics import NOTIFY_COMMIT
from fireteam_link.protocol.live_sync import ApplyResult, ChangeMessage, Store, apply_change
from fireteam_link.storage import record_change, transaction, views
from tests.api.conftest import HEADERS, LIVE, ORIGIN, Rig
from tests.api.test_http import FENCE, MESSAGE

pytestmark = [pytest.mark.phase8, pytest.mark.req("P8-R05"), pytest.mark.decision("0016")]


def receive(ws: WebSocketTestSession, kind: str) -> dict[str, Any]:
    for _ in range(30):
        value: dict[str, Any] = ws.receive_json()
        LIVE.validate(value)
        if value["type"] == kind:
            return value
    raise AssertionError(f"No {kind} frame received")


def test_snapshot_then_changes_converge_and_resume_after_disconnect(rig: Rig) -> None:
    rig.login()
    rig.tracker()
    snapshot = rig.client.get("/api/v1/snapshot").json()
    store = Store(snapshot["seq"], {"tracker": {"1": snapshot["trackers"][0]}})
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": store.seq})
        receive(ws, "health")
        rig.tracker(lat=405000100)
        # No MQTT hint is sent: the fallback poll must still deliver the committed row.
        frame = receive(ws, "change")
        assert (
            apply_change(
                store,
                ChangeMessage(
                    frame["seq"], frame["entity"], frame["key"], frame["op"], frame["data"]
                ),
            )
            is ApplyResult.APPLIED
        )
        created = rig.client.post("/api/v1/geofences", json=FENCE, headers=HEADERS).json()
        frame = receive(ws, "change")
        assert frame["seq"] == created["seq"]
        assert (
            apply_change(
                store,
                ChangeMessage(
                    frame["seq"], frame["entity"], frame["key"], frame["op"], frame["data"]
                ),
            )
            is ApplyResult.APPLIED
        )
    rig.tracker(lat=405000200)
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": store.seq})
        frame = receive(ws, "change")
        assert (
            apply_change(
                store,
                ChangeMessage(
                    frame["seq"], frame["entity"], frame["key"], frame["op"], frame["data"]
                ),
            )
            is ApplyResult.APPLIED
        )
        fresh = rig.client.get("/api/v1/snapshot").json()
        assert store.seq == fresh["seq"]
        assert list(store.entities["tracker"].values()) == fresh["trackers"]
        assert list(store.entities["geofence"].values()) == fresh["geofences"]


def test_uncommitted_changes_and_rollback_never_reach_websocket(rig: Rig) -> None:
    rig.login()
    rig.tracker()
    writer = rig.owner("state")
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": 1})
        receive(ws, "health")
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE trackers SET battery_mv = 3500 WHERE dev_id = 1")
        row = writer.execute("SELECT * FROM trackers").fetchone()
        record_change(writer, "tracker", "1", "upsert", views.tracker(row), rig.clock())
        rig.broker.client("state").publish(
            NOTIFY_COMMIT, {"schema": NOTIFY_COMMIT.schema, "service": "state", "seq": 2}
        )
        # A premature hint cannot publish the writer's uncommitted data.
        frame = receive(ws, "heartbeat")
        assert frame["seq"] == 1
        writer.execute("ROLLBACK")
        assert receive(ws, "heartbeat")["seq"] == 1
        rig.tracker(lat=405000300)
        frame = receive(ws, "change")
        assert frame["seq"] == 2
        assert frame["data"]["battery_v"] == 4.012
    writer.close()


@pytest.mark.parametrize(("after", "reason"), [(99, "after_seq_ahead"), (0, "after_seq_expired")])
def test_outside_retention_window_requires_resync(rig: Rig, after: int, reason: str) -> None:
    rig.login()
    rig.tracker()
    db = rig.owner("api")
    db.execute("DELETE FROM changes")
    db.close()
    assert rig.client.get("/api/v1/snapshot").json()["seq"] == 1
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": after})
        assert receive(ws, "resync")["reason"] == reason
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()


def test_more_than_500_changes_requires_resync(rig: Rig) -> None:
    rig.login()
    db = rig.owner("state")
    with transaction(db):
        for index in range(501):
            record_change(db, "tracker", "1", "upsert", {"dev_id": 1, "sample": index}, rig.clock())
    db.close()
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": 0})
        assert receive(ws, "resync")["reason"] == "lagging"


@pytest.mark.decision("0018")
def test_websocket_auth_origin_replacement_and_expiration(rig: Rig) -> None:
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 4401
    rig.login()
    with (
        pytest.raises(WebSocketDisconnect),
        rig.client.websocket_connect("/api/v1/live", headers={"Origin": "http://evil.example"}),
    ):
        pass
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as first:
        first.send_json({"type": "subscribe", "after_seq": 0})
        receive(first, "health")
        with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as second:
            second.send_json({"type": "subscribe", "after_seq": 0})
            receive(second, "health")
            with pytest.raises(WebSocketDisconnect) as replaced:
                first.receive_json()
            assert replaced.value.code == 4409
            rig.clock.now += 24 * 3_600_000
            with pytest.raises(WebSocketDisconnect) as expired:
                receive(second, "heartbeat")
            assert expired.value.code == 4401


@pytest.mark.parametrize(
    "subscription",
    [
        {},
        {"type": "subscribe", "after_seq": True},
        {"type": "subscribe", "after_seq": -1},
        {"type": "wrong", "after_seq": 0},
        {"type": "subscribe", "after_seq": 0, "extra": 1},
    ],
)
def test_malformed_subscription_is_closed(rig: Rig, subscription: dict[str, Any]) -> None:
    rig.login()
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json(subscription)
        with pytest.raises(WebSocketDisconnect) as closed:
            ws.receive_json()
        assert closed.value.code == 1008


def test_delivery_changes_follow_the_message_submission_commit(rig: Rig) -> None:
    rig.login()
    with rig.client.websocket_connect("/api/v1/live", headers={"Origin": ORIGIN}) as ws:
        ws.send_json({"type": "subscribe", "after_seq": 0})
        receive(ws, "health")
        result = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS).json()
        frames = [receive(ws, "change") for _ in range(4)]
        assert [f["seq"] for f in frames] == [1, 2, 3, 4]
        assert frames[-1]["seq"] == result["seq"]
        assert frames[-1]["data"] == result["message"]
        assert all(f["entity"] == "delivery" for f in frames[:3])
