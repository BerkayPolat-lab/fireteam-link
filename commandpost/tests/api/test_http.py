"""HTTP behavior and authoritative response contracts for Phase 8."""

import json
from typing import cast

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from fireteam_link.api.app import create_app
from fireteam_link.bus.topics import NOTIFY_GEOFENCES, RPC_OUTBOX_SUBMIT, RPC_REPLY_API
from tests.api.conftest import CONTRACT, HEADERS, ORIGIN, PASSPHRASE, REPO, Rig, validate

pytestmark = [pytest.mark.phase8]
FENCE = {
    "name": "Course bench",
    "polygon": {
        "type": "Polygon",
        "coordinates": [
            [[-74.0, 40.5], [-73.999, 40.5], [-73.999, 40.501], [-74.0, 40.501], [-74.0, 40.5]]
        ],
    },
}
MESSAGE = {"client_ref": "course-api-message-0001", "text": "Check in", "recipients": [1, 2, 3]}


@pytest.mark.req("P8-R03")
@pytest.mark.decision("0016")
def test_snapshot_is_schema_valid_and_matches_seeded_state(rig: Rig) -> None:
    rig.login()
    rig.tracker()
    db = rig.owner("state")
    db.executemany(
        "INSERT INTO trail_points VALUES (1, ?, 405000000, -740000000, ?)",
        [(rig.clock() // 1000 - 1, rig.clock()), (rig.clock() // 1000 - 4000, rig.clock())],
    )
    db.close()
    value = rig.client.get("/api/v1/snapshot").json()
    validate("Snapshot", value)
    assert value["seq"] == 1
    assert [d["dev_id"] for d in value["devices"]] == [1, 2, 3]
    assert value["trackers"][0]["battery_v"] == 4.012
    assert value["trackers"][0]["fix"]["lat"] == 40.5
    assert value["trackers"][0]["fix"]["speed_mps"] == 1.4
    assert len(value["trails"]["1"]) == 1
    assert value["services"] == {"api": True, "ingest": False, "state": False, "outbox": False}
    validate("Health", rig.client.get("/api/v1/health").json())


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0018")
@pytest.mark.parametrize(
    ("method", "path"),
    [
        ("get", "/snapshot"),
        ("get", "/messages"),
        ("get", "/alerts"),
        ("get", "/session"),
        ("post", "/messages"),
        ("post", "/geofences"),
        ("put", "/geofences/1"),
        ("delete", "/geofences/1"),
        ("get", "/trackers/1/trail?from_ms=0&to_ms=1"),
        ("get", "/tiles/sample.pmtiles"),
    ],
)
def test_every_protected_route_requires_a_session(rig: Rig, method: str, path: str) -> None:
    response = rig.client.request(method, "/api/v1" + path, headers=HEADERS)
    assert response.status_code == 401
    assert response.headers["content-type"].startswith("application/problem+json")
    validate("Problem", response.json())


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0018")
def test_origin_json_and_cookie_rules(rig: Rig) -> None:
    for headers in (
        {},
        {"Origin": "http://evil.example"},
        {"Origin": ORIGIN, "Content-Type": "text/plain"},
    ):
        result = rig.client.post("/api/v1/session", content='{"passphrase":"x"}', headers=headers)
        assert result.status_code == 403
    result = rig.client.post("/api/v1/session", json={"passphrase": PASSPHRASE}, headers=HEADERS)
    assert result.status_code == 204
    cookie = result.headers["set-cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=strict" in cookie
    assert "Path=/" in cookie
    assert "Secure" not in cookie
    validate("SessionInfo", rig.client.get("/api/v1/session").json())
    db = rig.owner("api")
    row = db.execute("SELECT * FROM sessions").fetchone()
    assert len(row["token_hash"]) == 32
    assert bytes(row["token_hash"]) != rig.client.cookies["fl_session"].encode()
    db.close()
    response = rig.client.delete("/api/v1/session", headers=HEADERS)
    assert response.status_code == 204
    assert rig.client.get("/api/v1/snapshot").status_code == 401


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0018")
def test_login_throttle_escalates_and_then_expires(rig: Rig) -> None:
    for delay in (60, 120, 240, 480, 900):
        for _ in range(4):
            assert (
                rig.client.post(
                    "/api/v1/session", json={"passphrase": "wrong"}, headers=HEADERS
                ).status_code
                == 401
            )
        response = rig.client.post("/api/v1/session", json={"passphrase": "wrong"}, headers=HEADERS)
        assert response.status_code == 429
        assert response.headers["retry-after"] == str(delay)
        correct = rig.client.post(
            "/api/v1/session", json={"passphrase": PASSPHRASE}, headers=HEADERS
        )
        assert correct.status_code == 429
        rig.clock.now += delay * 1000
    rig.login()
    assert rig.client.get("/api/v1/session").status_code == 200


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0018")
def test_sessions_survive_restart_expire_and_replace_the_previous_login(rig: Rig) -> None:
    rig.login()
    token = rig.client.cookies["fl_session"]
    config = rig.app.state.runtime.config
    with TestClient(create_app(config, rig.broker.client("api"), rig.clock)) as second:
        second.cookies.set("fl_session", token)
        assert second.get("/api/v1/session").status_code == 200
        response = second.post("/api/v1/session", json={"passphrase": PASSPHRASE}, headers=HEADERS)
        assert response.status_code == 204
        assert rig.client.get("/api/v1/session").status_code == 401
        rig.clock.now += 12 * 3_600_000
        assert second.get("/api/v1/session").status_code == 401
    rig.login()
    for _ in range(3):
        rig.clock.now += 7 * 3_600_000
        assert rig.client.get("/api/v1/session").status_code == 200
    rig.clock.now += 3 * 3_600_000
    assert rig.client.get("/api/v1/session").status_code == 401


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0016")
def test_geofence_crud_is_committed_before_notification(rig: Rig) -> None:
    rig.login()
    observed: list[int] = []
    db = rig.owner("state")
    rig.broker.client("state").subscribe(
        NOTIFY_GEOFENCES,
        lambda _m: observed.append(int(db.execute("SELECT count(*) FROM geofences").fetchone()[0])),
    )
    response = rig.client.post("/api/v1/geofences", json=FENCE, headers=HEADERS)
    assert response.status_code == 201
    validate("GeofenceWritten", response.json())
    ident = response.json()["geofence"]["geofence_id"]
    assert observed == [1]
    updated = rig.client.put(
        f"/api/v1/geofences/{ident}", json={**FENCE, "name": "Renamed"}, headers=HEADERS
    )
    assert updated.status_code == 200
    assert updated.json()["geofence"]["version"] == 2
    deleted = rig.client.delete(f"/api/v1/geofences/{ident}", headers=HEADERS)
    validate("SeqOnly", deleted.json())
    assert deleted.json()["seq"] == 3
    assert rig.client.get("/api/v1/snapshot").json()["geofences"] == []
    assert rig.client.delete(f"/api/v1/geofences/{ident}", headers=HEADERS).status_code == 404
    assert [m.payload["version"] for m in rig.broker.on(NOTIFY_GEOFENCES.filter)] == [1, 2, 3]
    assert db.execute("SELECT deleted_at_ms FROM geofences").fetchone()[0] == rig.clock()
    db.close()


@pytest.mark.req("P8-R04")
@pytest.mark.parametrize(
    "mutation", ["open", "crossed", "tiny", "huge", "holes", "badcoord", "extra", "dateline"]
)
def test_invalid_geofences_are_refused(rig: Rig, mutation: str) -> None:
    rig.login()
    body = json.loads(json.dumps(FENCE))
    ring = body["polygon"]["coordinates"][0]
    if mutation == "open":
        ring.pop()
    elif mutation == "crossed":
        ring[1], ring[2] = ring[2], ring[1]
    elif mutation == "tiny":
        body["polygon"]["coordinates"] = [[[0, 0], [0.000001, 0], [0, 0.000001], [0, 0]]]
    elif mutation == "huge":
        body["polygon"]["coordinates"] = [[[0, 0], [1, 0], [1, 1], [0, 0]]]
    elif mutation == "holes":
        body["polygon"]["coordinates"].append(ring)
    elif mutation == "badcoord":
        ring[1] = [181, 40]
    elif mutation == "extra":
        body["extra"] = True
    else:
        body["polygon"]["coordinates"] = [[[-179.9, 0], [179.9, 0], [179.9, 0.001], [-179.9, 0]]]
    response = rig.client.post("/api/v1/geofences", json=body, headers=HEADERS)
    assert response.status_code == 422
    validate("ValidationProblem", response.json())
    assert rig.client.get("/api/v1/snapshot").json()["geofences"] == []


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0043")
def test_message_submission_uses_outbox_rpc_and_idempotency(rig: Rig) -> None:
    rig.login()
    first = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS)
    assert first.status_code == 201
    validate("MessageWritten", first.json())
    assert len(first.json()["message"]["deliveries"]) == 3
    again = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS)
    assert again.json() == first.json()
    conflict = rig.client.post(
        "/api/v1/messages", json={**MESSAGE, "text": "Changed"}, headers=HEADERS
    )
    assert conflict.status_code == 409
    unknown = rig.client.post(
        "/api/v1/messages",
        json={**MESSAGE, "client_ref": "course-unknown-0001", "recipients": [5]},
        headers=HEADERS,
    )
    assert unknown.status_code == 422
    submitted = rig.broker.on(RPC_OUTBOX_SUBMIT.filter)
    assert all(m.response_topic == "fl/v1/rpc/reply/api" and m.correlation for m in submitted)


@pytest.mark.req("P8-R04")
@pytest.mark.parametrize("text", ["", "a" * 49, "café", "Hello\n", "\x00", "curly \u2019"])
def test_message_validation_rejects_non_ascii_without_conversion(rig: Rig, text: str) -> None:
    rig.login()
    response = rig.client.post("/api/v1/messages", json={**MESSAGE, "text": text}, headers=HEADERS)
    assert response.status_code == 422
    assert rig.broker.on(RPC_OUTBOX_SUBMIT.filter) == []


@pytest.mark.req("P8-R04")
@pytest.mark.decision("0043")
def test_lost_rpc_reply_is_unknown_and_retry_keeps_the_same_message(rig: Rig) -> None:
    rig.login()
    rig.broker._subs = [s for s in rig.broker._subs if s[1] != "fl/v1/rpc/reply/api"]
    response = rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS)
    assert response.status_code == 503
    assert response.headers["retry-after"] == "1"
    assert "unknown" in response.json()["detail"]
    assert rig.outbox.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1
    rt = rig.app.state.runtime
    rig.broker.client("api").subscribe(
        RPC_REPLY_API,
        rt.dispatch(rt.reply),
    )
    assert rig.client.post("/api/v1/messages", json=MESSAGE, headers=HEADERS).status_code == 201
    assert rig.outbox.db.execute("SELECT count(*) FROM messages").fetchone()[0] == 1


@pytest.mark.req("P8-R03")
def test_histories_trails_and_tiles_validate_and_paginate(rig: Rig) -> None:
    rig.login()
    for index in range(3):
        rig.client.post(
            "/api/v1/messages",
            json={**MESSAGE, "client_ref": f"course-message-{index:04d}"},
            headers=HEADERS,
        )
    first = rig.client.get("/api/v1/messages?limit=2").json()
    validate("MessagePage", first)
    assert [m["message_id"] for m in first["messages"]] == [3, 2]
    second = rig.client.get(f"/api/v1/messages?before_id={first['next_before_id']}&limit=2").json()
    assert [m["message_id"] for m in second["messages"]] == [1]
    assert second["next_before_id"] is None
    validate("AlertPage", rig.client.get("/api/v1/alerts").json())
    assert rig.client.get("/api/v1/messages?limit=201").status_code == 422
    assert rig.client.get("/api/v1/trackers/1/trail?from_ms=0&to_ms=1").status_code == 200
    assert rig.client.get("/api/v1/trackers/9/trail?from_ms=0&to_ms=1").status_code == 404
    assert rig.client.get("/api/v1/trackers/1/trail?from_ms=1&to_ms=0").status_code == 422
    assert rig.client.get("/api/v1/tiles/missing.pmtiles").status_code == 404
    target = rig.path.parent / "sample.pmtiles"
    target.write_bytes(b"course-basemap")
    response = rig.client.get("/api/v1/tiles/sample.pmtiles", headers={"Range": "bytes=0-5"})
    assert response.status_code == 206
    assert response.content == b"course"
    assert (
        rig.client.get("/api/v1/tiles/sample.pmtiles", headers={"Range": "bytes=-"}).status_code
        == 416
    )
    assert (
        rig.client.get("/api/v1/tiles/sample.pmtiles", headers={"Range": "bytes=999-"}).status_code
        == 416
    )


@pytest.mark.req("P8-R07")
@pytest.mark.decision("0016")
@pytest.mark.decision("0044")
def test_served_contract_matches_authoritative_document_and_registered_routes(rig: Rig) -> None:
    assert rig.app.openapi() == CONTRACT
    encoded = json.loads((REPO / "commandpost/src/fireteam_link/api/openapi.json").read_text())
    assert encoded == CONTRACT
    routes = [cast(APIRoute, r) for r in rig.app.routes]
    paths = {r.path: r for r in routes}
    assert set(paths) == set(CONTRACT["paths"])
    for path, entry in CONTRACT["paths"].items():
        if path.endswith("/live"):
            continue
        expected = {
            method.upper() for method in entry if method in {"get", "post", "put", "delete"}
        }
        actual = set().union(*(r.methods or set() for r in routes if r.path == path))
        assert actual == expected


@pytest.mark.req("P8-R07")
@pytest.mark.parametrize("range_header", ["bytes=0-1,4-5", "invalid"])
def test_tiles_validate_the_single_range_header_contract(rig: Rig, range_header: str) -> None:
    rig.login()
    (rig.path.parent / "sample.pmtiles").write_bytes(b"course-basemap")
    response = rig.client.get("/api/v1/tiles/sample.pmtiles", headers={"Range": range_header})
    assert response.status_code == 422
    validate("ValidationProblem", response.json())


@pytest.mark.req("P8-R07")
def test_large_resource_ids_do_not_overflow_sqlite(rig: Rig) -> None:
    rig.login()
    huge = 10**100
    response = rig.client.get(f"/api/v1/messages?before_id={huge}")
    assert response.status_code == 200
    validate("MessagePage", response.json())
    assert rig.client.delete(f"/api/v1/geofences/{huge}", headers=HEADERS).status_code == 404
