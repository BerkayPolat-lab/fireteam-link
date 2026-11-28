"""HTTP routes, WebSocket messages, and synchronization cases (plan P3, access rules from P5)."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from jsonschema import Draft202012Validator
from openapi_spec_validator import validate

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R15"),
    pytest.mark.decision("0016"),
    pytest.mark.decision("0018"),
]

REPO = Path(__file__).resolve().parents[3]
API = REPO / "protocol" / "api"
PLAN = REPO / "docs" / "phase1-pi-browser-plan.md"
PREFIX = "/api/v1"


def load_openapi() -> dict[str, Any]:
    doc: dict[str, Any] = yaml.safe_load((API / "openapi.yaml").read_text())
    return doc


def load_json(path: Path) -> Any:
    return json.loads(path.read_text())


def constants_pi() -> dict[str, Any]:
    pi: dict[str, Any] = load_json(REPO / "protocol" / "constants.json")["pi"]
    return pi


def component(name: str) -> Draft202012Validator:
    doc = load_openapi()
    root = {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "$ref": f"#/components/schemas/{name}",
        "components": doc["components"],
    }
    return Draft202012Validator(root)


def schema(name: str) -> dict[str, Any]:
    found: dict[str, Any] = load_openapi()["components"]["schemas"][name]
    return found


def test_openapi_document_is_valid() -> None:
    doc = load_openapi()
    assert doc["openapi"].startswith("3.1")
    validate(doc)


# Plan P3 route table: (method, path) -> (success codes, notable error codes).
ROUTES: dict[tuple[str, str], tuple[set[str], set[str]]] = {
    ("post", "/session"): ({"204"}, {"401", "429"}),
    ("delete", "/session"): ({"204"}, set()),
    ("get", "/session"): ({"200"}, {"401"}),
    ("get", "/health"): ({"200"}, set()),
    ("get", "/snapshot"): ({"200"}, set()),
    ("get", "/trackers/{dev_id}/trail"): ({"200"}, {"404", "422"}),
    ("get", "/alerts"): ({"200"}, set()),
    ("post", "/geofences"): ({"201"}, {"422"}),
    ("put", "/geofences/{id}"): ({"200"}, {"404", "422"}),
    ("delete", "/geofences/{id}"): ({"200"}, {"404"}),
    ("post", "/messages"): ({"201"}, {"409", "422", "503"}),
    ("get", "/messages"): ({"200"}, set()),
    ("get", "/live"): ({"101"}, set()),
    ("get", "/tiles/{name}.pmtiles"): ({"200", "206"}, {"416"}),
}
METHODS = {"get", "put", "post", "delete", "patch", "head", "options"}


def operations() -> dict[tuple[str, str], dict[str, Any]]:
    ops: dict[tuple[str, str], dict[str, Any]] = {}
    for path, item in load_openapi()["paths"].items():
        assert path.startswith(PREFIX + "/"), path
        for method, op in item.items():
            if method in METHODS:
                ops[(method, path.removeprefix(PREFIX))] = op
    return ops


def test_every_plan_route_exists_with_its_codes() -> None:
    ops = operations()
    assert set(ops) == set(ROUTES), "routes differ from the plan's P3 table"
    for key, (success, errors) in ROUTES.items():
        codes = set(ops[key]["responses"])
        assert success <= codes, key
        assert errors <= codes, key
        assert {c for c in codes if c.startswith(("1", "2"))} == success, key


def test_session_is_required_except_login_and_health() -> None:
    doc = load_openapi()
    assert doc["security"] == [{"sessionCookie": []}]
    scheme = doc["components"]["securitySchemes"]["sessionCookie"]
    assert scheme == scheme | {"type": "apiKey", "in": "cookie"}
    open_routes = {key for key, op in operations().items() if op.get("security") == []}
    assert open_routes == {("post", "/session"), ("get", "/health")}
    for key, op in operations().items():
        if key not in open_routes and key != ("get", "/live"):
            assert "401" in op["responses"], key


def test_errors_are_problem_details() -> None:
    problem = schema("Problem")
    assert set(problem["required"]) == {"type", "title", "status"}
    for key, op in operations().items():
        for code, response in op["responses"].items():
            if code.startswith(("4", "5")) and code != "416":
                ref = response.get("$ref")
                if ref:
                    response = load_openapi()["components"]["responses"][ref.rsplit("/", 1)[1]]
                assert "application/problem+json" in response["content"], (key, code)


def test_writes_return_seq() -> None:
    for name in ("GeofenceWritten", "SeqOnly", "MessageWritten"):
        assert "seq" in schema(name)["required"]


def test_login_throttle_and_outbox_timeout_are_documented() -> None:
    pi = constants_pi()
    ops = operations()
    retry = ops[("post", "/session")]["responses"]["429"]["headers"]["Retry-After"]["schema"]
    assert retry["maximum"] == pi["login_lockout_max_s"]
    description = ops[("post", "/messages")]["description"]
    assert f"{pi['rpc_timeout_ms']} ms" in description
    assert "client_ref" in description
    assert "409" in description
    assert "503" in description


@pytest.mark.decision("0019")
def test_tiles_route_supports_ranges() -> None:
    op = operations()[("get", "/tiles/{name}.pmtiles")]
    params = {p["name"]: p for p in op["parameters"]}
    assert params["Range"]["in"] == "header"
    assert "Content-Range" in op["responses"]["206"]["headers"]


def test_live_route_documents_close_codes_and_schema() -> None:
    pi = constants_pi()
    op = operations()[("get", "/live")]
    codes = op["x-websocket"]["close_codes"]
    assert set(codes) == {str(pi["ws_close_unauthorized"]), str(pi["ws_close_replaced"])}
    assert op["x-websocket"]["messages"] == "live.schema.json"
    assert "live.schema.json" in load_openapi()["info"]["description"]


def test_schemas_embed_constants_limits() -> None:
    pi = constants_pi()
    packet = load_json(REPO / "protocol" / "constants.json")["packet"]
    text = schema("MessageText")
    assert text["maxLength"] == packet["max_command_text"]
    lo, hi = packet["command_text_min_byte"], packet["command_text_max_byte"]
    assert text["pattern"] == f"^[\\x{lo:02X}-\\x{hi:02X}]{{1,{packet['max_command_text']}}}$"
    name = schema("GeofenceName")
    assert name["maxLength"] == pi["geofence_name_max_chars"]
    ring = schema("Polygon")["properties"]["coordinates"]["items"]
    assert ring["minItems"] == pi["geofence_positions_min"]
    assert ring["maxItems"] == pi["geofence_positions_max"]
    assert schema("Polygon")["x-fl-area-min-m2"] == pi["geofence_area_min_m2"]
    assert schema("Polygon")["x-fl-area-max-m2"] == pi["geofence_area_max_m2"]
    dev = schema("DevId")
    assert (dev["minimum"], dev["maximum"]) == (packet["tracker_id_min"], packet["tracker_id_max"])
    attempts = schema("Delivery")["properties"]["attempts"]
    timing = load_json(REPO / "protocol" / "constants.json")["timing"]
    assert attempts["maximum"] == timing["command_max_attempts"]


def test_snapshot_config_matches_constants() -> None:
    pi = constants_pi()
    timing = load_json(REPO / "protocol" / "constants.json")["timing"]

    def comms_loss_s(interval_ms: int) -> int:
        ms: int = (
            timing["comms_loss_intervals"] * interval_ms * timing["comms_loss_jitter_pct"] // 100
            + timing["comms_loss_margin_ms"]
        )
        assert ms % 1000 == 0
        return ms // 1000

    props = schema("SnapshotConfig")["properties"]
    assert props["trail_window_minutes"]["const"] == pi["snapshot_trail_minutes"]
    assert props["max_text_chars"]["const"] == 48
    assert props["comms_loss_moving_s"]["const"] == comms_loss_s(timing["status_moving_ms"])
    assert props["comms_loss_still_s"]["const"] == comms_loss_s(timing["status_still_ms"])


def plan_snapshot() -> dict[str, Any]:
    blocks = re.findall(r"```json\n(.*?)```", PLAN.read_text(), flags=re.DOTALL)
    snapshots = [json.loads(b) for b in blocks if '"server_time_ms"' in b]
    assert len(snapshots) == 1
    found: dict[str, Any] = snapshots[0]
    return found


def test_plan_snapshot_example_validates() -> None:
    snapshot = plan_snapshot()
    # The plan abbreviates the flags object; the contract requires every flag.
    for tracker in snapshot["trackers"]:
        defaults = dict.fromkeys(schema("TrackerFlags")["required"], False)
        tracker["flags"] = defaults | tracker["flags"]
    component("Snapshot").validate(snapshot)


def test_openapi_snapshot_example_validates() -> None:
    for example in schema("Snapshot")["examples"]:
        component("Snapshot").validate(example)


VALID_BODIES: dict[str, list[Any]] = {
    "MessageIn": [
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "Hold at checkpoint B", "recipients": [1, 2]},
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "~" * 48, "recipients": "all"},
    ],
    "GeofenceIn": [
        {
            "name": "Rally point",
            "polygon": {
                "type": "Polygon",
                "coordinates": [
                    [[-73.97, 40.78], [-73.96, 40.78], [-73.96, 40.79], [-73.97, 40.78]]
                ],
            },
        }
    ],
}
INVALID_BODIES: dict[str, list[Any]] = {
    "MessageIn": [
        {
            "client_ref": "q3Zk8vN1xT0bLm4R",
            "text": "Caf\N{LATIN SMALL LETTER E WITH ACUTE}",
            "recipients": [1],
        },
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "A" * 49, "recipients": [1]},
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "", "recipients": [1]},
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "Hi", "recipients": []},
        {"client_ref": "q3Zk8vN1xT0bLm4R", "text": "Hi", "recipients": [254]},
        {"client_ref": "short", "text": "Hi", "recipients": [1]},
        {"text": "Hi", "recipients": [1]},
    ],
    "GeofenceIn": [
        {"name": "", "polygon": {"type": "Polygon", "coordinates": [[[0, 0]] * 4]}},
        {"name": "N" * 41, "polygon": {"type": "Polygon", "coordinates": [[[0, 0]] * 4]}},
        {"name": "Few", "polygon": {"type": "Polygon", "coordinates": [[[0, 0]] * 3]}},
        {"name": "Many", "polygon": {"type": "Polygon", "coordinates": [[[0, 0]] * 201]}},
        {"name": "Holes", "polygon": {"type": "Polygon", "coordinates": [[[0, 0]] * 4] * 2}},
        {"name": "Circle", "polygon": {"type": "Point", "coordinates": [0, 0]}},
        {"name": "Lat", "polygon": {"type": "Polygon", "coordinates": [[[0, 91]] * 4]}},
    ],
}


@pytest.mark.parametrize("name", sorted(VALID_BODIES))
def test_request_bodies(name: str) -> None:
    validator = component(name)
    for body in VALID_BODIES[name]:
        validator.validate(body)
    for body in INVALID_BODIES[name]:
        assert not validator.is_valid(body), body


# live.schema.json

LIVE_VALID: list[Any] = [
    {"type": "subscribe", "after_seq": 18234},
    {"type": "subscribe", "after_seq": 0},
    {
        "type": "change",
        "seq": 18235,
        "committed_at_ms": 1794787261000,
        "entity": "alert",
        "key": "7",
        "op": "upsert",
        "data": {"alert_id": 7, "kind": "sos"},
    },
    {"type": "heartbeat", "seq": 18235, "server_time_ms": 1794787270000},
    {
        "type": "health",
        "services": {"ingest": True, "state": True, "outbox": False, "api": True},
        "gateway": {"connected": True, "radio_profile": "FL1"},
        "clock_skew_s": 0.4,
    },
    {"type": "resync", "reason": "lagging"},
    {"type": "resync", "reason": "after_seq_expired"},
]
LIVE_INVALID: list[Any] = [
    {"type": "subscribe"},
    {"type": "subscribe", "after_seq": -1},
    {"type": "subscribe", "after_seq": 1, "extra": True},
    {
        "type": "change",
        "seq": 0,
        "committed_at_ms": 1,
        "entity": "alert",
        "key": "7",
        "op": "upsert",
        "data": {},
    },
    {
        "type": "change",
        "seq": 1,
        "committed_at_ms": 1,
        "entity": "alert",
        "key": "7",
        "op": "merge",
        "data": {},
    },
    {
        "type": "change",
        "seq": 1,
        "committed_at_ms": 1,
        "entity": "weather",
        "key": "7",
        "op": "upsert",
        "data": {},
    },
    {"type": "heartbeat", "seq": 1},
    {"type": "health", "services": {"ingest": True}, "gateway": {}, "clock_skew_s": None},
    {"type": "resync", "reason": "because"},
    {"type": "snapshot", "seq": 1},
]


def live_validator() -> Draft202012Validator:
    return Draft202012Validator(load_json(API / "live.schema.json"))


def test_live_schema_is_valid() -> None:
    live = load_json(API / "live.schema.json")
    assert live["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(live)
    kinds = {d["properties"]["type"]["const"] for d in live["$defs"].values() if "properties" in d}
    assert kinds == {"subscribe", "change", "heartbeat", "health", "resync"}


@pytest.mark.parametrize("message", LIVE_VALID, ids=lambda m: str(m.get("type")))
def test_live_schema_accepts(message: Any) -> None:
    live_validator().validate(message)


@pytest.mark.parametrize("message", LIVE_INVALID, ids=lambda m: str(m.get("type")))
def test_live_schema_rejects(message: Any) -> None:
    assert not live_validator().is_valid(message)


# sync-cases.md and sync-cases.json

REQUIRED_COVERS = {
    "snapshot_then_updates",
    "missed_update",
    "duplicate_update",
    "stalled_stream",
    "reconnect",
    "expired_after_seq",
    "server_lag",
    "delete_op",
}


def test_sync_cases_cover_required_cases() -> None:
    doc = load_json(API / "sync-cases.json")
    assert set(doc["required_covers"]) == REQUIRED_COVERS
    covered = {c for case in doc["cases"] for c in case["covers"]}
    assert covered >= REQUIRED_COVERS


def test_sync_cases_md_and_json_list_same_ids() -> None:
    doc = load_json(API / "sync-cases.json")
    json_ids = [case["id"] for case in doc["cases"]]
    md_ids = re.findall(r"^### (SC-\d+):", (API / "sync-cases.md").read_text(), flags=re.M)
    assert md_ids == json_ids
    assert len(set(json_ids)) == len(json_ids)


def test_sync_case_messages_follow_live_schema() -> None:
    validator = live_validator()
    for case in load_json(API / "sync-cases.json")["cases"]:
        for step in case["steps"]:
            assert ("message" in step) != ("event" in step), case["id"]
            if "message" in step:
                validator.validate(step["message"])
            if "sends" in step["expect"]:
                validator.validate(step["expect"]["sends"])


def test_markdown_has_one_sentence_per_line() -> None:
    for path in (API / "sync-cases.md",):
        in_code = False
        for line in path.read_text().splitlines():
            if line.startswith("```"):
                in_code = not in_code
            if in_code or line.lstrip().startswith("|"):
                continue
            assert "\N{EM DASH}" not in line
            body = re.sub(r"^\s*(\d+\.|-)\s+", "", line)
            assert not re.search(r"[a-z0-9`)]\. +[A-Z`]", body), line


def test_live_change_data_has_a_schema_for_every_entity() -> None:
    change = load_json(API / "live.schema.json")["$defs"]["change"]
    mapping = change["x-fl-data-schemas"]
    assert set(mapping) == set(change["properties"]["entity"]["enum"])
    components = load_openapi()["components"]["schemas"]
    assert set(mapping.values()) <= set(components)


def test_snapshot_entities_are_valid_change_data() -> None:
    """A change carries the same shape as the snapshot, so snapshot entities validate as data."""
    mapping = load_json(API / "live.schema.json")["$defs"]["change"]["x-fl-data-schemas"]
    snapshot = load_openapi()["components"]["schemas"]["Snapshot"]["examples"][0]
    data = {
        "device": snapshot["devices"][0],
        "tracker": snapshot["trackers"][0],
        "trail_point": {"dev_id": 2, "point": snapshot["trails"]["2"][0]},
        "gateway": snapshot["gateway"],
    }
    for entity, value in data.items():
        errors = [e.message for e in component(mapping[entity]).iter_errors(value)]
        assert errors == [], entity
    bad = {"dev_id": 2, "point": [1794787194, 91.0, 0.0]}
    assert not component(mapping["trail_point"]).is_valid(bad)
