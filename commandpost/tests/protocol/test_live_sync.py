"""Executes protocol/api/sync-cases.json against the reference sync model (plan P3)."""

import json
from pathlib import Path
from typing import Any, cast

import pytest

from fireteam_link.protocol import live_sync
from fireteam_link.protocol.live_sync import (
    Action,
    ApplyResult,
    ChangeMessage,
    LiveClient,
    LiveServerSession,
    Outcome,
    ServerOutcome,
    Store,
    apply_change,
    reconnect_delay_ms,
)

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R15"),
    pytest.mark.decision("0016"),
    pytest.mark.decision("0018"),
]

REPO = Path(__file__).resolve().parents[3]
CASES: list[dict[str, Any]] = json.loads(
    (REPO / "protocol" / "api" / "sync-cases.json").read_text()
)["cases"]


def entities_of(raw: Any) -> live_sync.Entities:
    return {entity: dict(rows) for entity, rows in cast(dict[str, Any], raw).items()}


def client_step(client: LiveClient, step: dict[str, Any]) -> Outcome:
    if "message" in step:
        m = step["message"]
        match m["type"]:
            case "change":
                change = ChangeMessage(m["seq"], m["entity"], m["key"], m["op"], m["data"])
                return client.on_change(change)
            case "heartbeat":
                return client.on_heartbeat(m["seq"])
            case "resync":
                return client.on_resync_message()
    e = step["event"]
    match e["kind"]:
        case "snapshot":
            return client.on_snapshot(e["seq"], entities_of(e["entities"]))
        case "silence":
            return client.on_silence(e["ms"])
        case "close":
            return client.on_close(e["code"])
        case "connect_failed":
            return client.on_connect_failed()
    raise AssertionError(f"unknown client step {step}")


def server_step(server: LiveServerSession, step: dict[str, Any]) -> ServerOutcome:
    if "message" in step:
        assert step["message"]["type"] == "subscribe"
        return server.subscribe(step["message"]["after_seq"])
    e = step["event"]
    match e["kind"]:
        case "commit":
            return server.commit(e["count"])
        case "send":
            return server.send(e["count"])
    raise AssertionError(f"unknown server step {step}")


def run_client_case(case: dict[str, Any]) -> None:
    initial = case["initial"]
    store = Store(initial["seq"], entities_of(initial["entities"])) if initial["synced"] else None
    client = LiveClient(store)
    for index, step in enumerate(case["steps"], start=1):
        expect = step["expect"]
        outcome = client_step(client, step)
        where = f"{case['id']} step {index}"
        assert outcome.action == expect["action"], where
        assert outcome.delay_ms == expect.get("delay_ms"), where
        assert client.store.seq == expect["seq"], where
        if "sends" in expect:
            assert expect["sends"] == {"type": "subscribe", "after_seq": outcome.after_seq}, where
        else:
            assert outcome.after_seq is None, where
    assert client.store.seq == case["final"]["seq"]
    assert client.store.entities == case["final"]["entities"]


def run_server_case(case: dict[str, Any]) -> None:
    initial = case["initial"]
    server = LiveServerSession(initial["oldest_retained_seq"], initial["newest_seq"])
    for index, step in enumerate(case["steps"], start=1):
        expect = step["expect"]
        outcome = server_step(server, step)
        where = f"{case['id']} step {index}"
        assert outcome.action == expect["action"], where
        assert outcome.queued == expect["queued"], where
        assert outcome.reason == expect.get("reason"), where
        if outcome.reason is not None:
            assert expect["sends"] == {"type": "resync", "reason": outcome.reason}, where


@pytest.mark.parametrize("case", CASES, ids=[c["id"] for c in CASES])
def test_sync_case(case: dict[str, Any]) -> None:
    if case["side"] == "client":
        run_client_case(case)
    else:
        assert case["side"] == "server"
        run_server_case(case)


def test_model_constants_match_constants_json() -> None:
    pi = json.loads((REPO / "protocol" / "constants.json").read_text())["pi"]
    assert pi["ws_heartbeat_ms"] == live_sync.WS_HEARTBEAT_MS
    assert pi["ws_dead_after_ms"] == live_sync.WS_DEAD_AFTER_MS
    assert pi["ws_reconnect_min_ms"] == live_sync.WS_RECONNECT_MIN_MS
    assert pi["ws_reconnect_max_ms"] == live_sync.WS_RECONNECT_MAX_MS
    assert pi["ws_max_lag_changes"] == live_sync.WS_MAX_LAG_CHANGES
    assert pi["ws_stalled_heartbeats"] == live_sync.WS_STALLED_HEARTBEATS
    assert pi["ws_close_unauthorized"] == live_sync.WS_CLOSE_UNAUTHORIZED
    assert pi["ws_close_replaced"] == live_sync.WS_CLOSE_REPLACED


def test_reconnect_delays() -> None:
    assert [reconnect_delay_ms(n) for n in range(7)] == [500, 1000, 2000, 4000, 5000, 5000, 5000]
    assert reconnect_delay_ms(10_000) == 5000
    with pytest.raises(ValueError, match="negative"):
        reconnect_delay_ms(-1)


def test_apply_change_is_idempotent_by_full_state() -> None:
    store = Store(seq=1, entities={"tracker": {"2": {"battery_v": 4.0}}})
    change = ChangeMessage(2, "tracker", "2", "upsert", {"battery_v": 3.9})
    assert apply_change(store, change) is ApplyResult.APPLIED
    snapshot = json.dumps(store.entities, sort_keys=True)
    assert apply_change(store, change) is ApplyResult.IGNORED
    assert json.dumps(store.entities, sort_keys=True) == snapshot
    change.data["battery_v"] = 0.0
    assert store.entities["tracker"]["2"] == {"battery_v": 3.9}, "the store keeps its own copy"


def test_dead_timer_counts_from_last_message() -> None:
    client = LiveClient(Store(seq=5))
    assert client.on_silence(live_sync.WS_HEARTBEAT_MS).action is Action.OK
    assert client.on_heartbeat(5).action is Action.OK
    assert client.on_silence(live_sync.WS_DEAD_AFTER_MS - 1).action is Action.OK
    assert client.on_silence(1) == Outcome(Action.RECONNECT, delay_ms=500)


@pytest.mark.decision("0020")
def test_server_rejects_inconsistent_retention() -> None:
    with pytest.raises(ValueError, match="oldest_retained_seq"):
        LiveServerSession(oldest_retained_seq=10, newest_seq=5)
    server = LiveServerSession(oldest_retained_seq=1, newest_seq=10)
    server.purge(11)
    assert server.subscribe(10).action is live_sync.ServerAction.REPLAY
    assert server.subscribe(9).reason == "after_seq_expired"
