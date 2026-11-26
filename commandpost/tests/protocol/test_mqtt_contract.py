"""MQTT topics, payload schemas, and broker ACL (plan P1)."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

pytestmark = [
    pytest.mark.phase1,
    pytest.mark.req("P1-R13"),
    pytest.mark.decision("0014"),
    pytest.mark.decision("0013"),
]

REPO = Path(__file__).resolve().parents[3]
MQTT = REPO / "protocol" / "mqtt"
EXAMPLES = MQTT / "examples"
MOSQUITTO = REPO / "deploy" / "mosquitto"
PLAN = REPO / "docs" / "phase1-pi-browser-plan.md"
SERVICES = ("ingest", "state", "outbox", "api")


def load(path: Path) -> Any:
    return json.loads(path.read_text())


def schema_files() -> list[Path]:
    return sorted(MQTT.glob("*.schema.json"))


def topics() -> list[dict[str, Any]]:
    data = load(MQTT / "topics.json")
    entries: list[dict[str, Any]] = data["topics"]
    return entries


def validator(stem: str) -> Draft202012Validator:
    return Draft202012Validator(load(MQTT / f"{stem}.schema.json"))


def example_params(kind: str) -> list[Any]:
    return [
        pytest.param(path, id=f"{path.parent.name}/{path.stem}")
        for path in sorted((EXAMPLES / kind).glob("*/*.json"))
    ]


def stem_of(schema_id: str) -> str:
    return schema_id.replace("/", ".v")


@pytest.mark.parametrize("path", schema_files(), ids=lambda p: p.name)
def test_schema_is_valid_2020_12(path: Path) -> None:
    schema = load(path)
    assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"
    Draft202012Validator.check_schema(schema)
    assert path.name == schema["$id"].rsplit("/", 1)[1]


@pytest.mark.parametrize("path", schema_files(), ids=lambda p: p.name)
def test_schema_is_strict_and_names_itself(path: Path) -> None:
    schema = load(path)
    branches = schema.get("oneOf", [schema])
    prefix, version = path.name.removesuffix(".schema.json").rsplit(".v", 1)
    schema_id = f"{prefix}/{version}"
    for branch in branches:
        assert branch["additionalProperties"] is False
        assert "schema" in branch["required"]
        assert branch["properties"]["schema"] == {"const": schema_id}


@pytest.mark.parametrize("path", example_params("valid"))
def test_valid_example_validates(path: Path) -> None:
    validator(path.parent.name).validate(load(path))


@pytest.mark.parametrize("path", example_params("invalid"))
def test_invalid_example_fails(path: Path) -> None:
    errors = list(validator(path.parent.name).iter_errors(load(path)))
    assert errors, f"{path} unexpectedly validates"


def test_every_schema_has_examples() -> None:
    for path in schema_files():
        stem = path.name.removesuffix(".schema.json")
        assert len(list((EXAMPLES / "valid" / stem).glob("*.json"))) >= 1, stem
        assert len(list((EXAMPLES / "invalid" / stem).glob("*.json"))) >= 2, stem
    example_dirs = {p.name for p in (EXAMPLES / "valid").iterdir()}
    example_dirs |= {p.name for p in (EXAMPLES / "invalid").iterdir()}
    assert example_dirs == {p.name.removesuffix(".schema.json") for p in schema_files()}


def test_every_topic_has_schema_and_valid_example() -> None:
    files = {p.name for p in schema_files()}
    used = set()
    for entry in topics():
        stem = stem_of(entry["schema"])
        assert entry["schema_file"] == f"{stem}.schema.json"
        assert entry["schema_file"] in files
        assert list((EXAMPLES / "valid" / stem).glob("*.json"))
        used.add(entry["schema_file"])
    assert used == files, "every schema belongs to a topic"


def plan_json_examples() -> list[dict[str, Any]]:
    blocks = re.findall(r"```json\n(.*?)```", PLAN.read_text(), flags=re.DOTALL)
    parsed = [json.loads(block) for block in blocks]
    return [p for p in parsed if isinstance(p, dict) and str(p.get("schema", "")).startswith("fl.")]


def test_plan_examples_are_included_and_validate() -> None:
    examples = plan_json_examples()
    assert {e["schema"] for e in examples} == {"fl.up.urgent/1", "fl.down.command/1"}
    for example in examples:
        stem = stem_of(example["schema"])
        validator(stem).validate(example)
        committed = [load(p) for p in (EXAMPLES / "valid" / stem).glob("*.json")]
        assert example in committed, f"plan example for {stem} is not committed verbatim"


def test_uplink_examples_have_consistent_msg_key() -> None:
    for path in (EXAMPLES / "valid").glob("fl.up.*/*.json"):
        ex = load(path)
        assert ex["msg_key"] == f"{ex['dev_id']}:{ex['key_ver']}:{ex['counter']}", path


PLAN_TOPICS = {
    # topic: (publishers, subscribers, qos, retained, expiry_s)
    "fl/v1/up/status/{dev}": (["ingest"], ["state"], 1, False, None),
    "fl/v1/up/urgent/{dev}": (["ingest"], ["state"], 1, False, None),
    "fl/v1/up/command-ack/{dev}": (["ingest"], ["outbox"], 1, False, None),
    "fl/v1/down/event-ack/{dev}": (["state"], ["ingest"], 1, False, 10),
    "fl/v1/down/command/{dev}": (["outbox"], ["ingest"], 1, False, 10),
    "fl/v1/down/result/{dev}": (["ingest"], ["outbox"], 1, False, None),
    "fl/v1/rpc/outbox/submit": (["api"], ["outbox"], 1, False, 5),
    "fl/v1/rpc/reply/api": (["outbox"], ["api"], 1, False, 5),
    "fl/v1/notify/geofences": (["api"], ["state"], 1, False, None),
    "fl/v1/notify/commit": (["ingest", "state", "outbox"], ["api"], 0, False, None),
    "fl/v1/svc/{service}/online": (list(SERVICES), ["api"], 1, True, None),
}


def test_topics_match_plan_table() -> None:
    actual = {
        t["topic"]: (t["publishers"], t["subscribers"], t["qos"], t["retained"], t["expiry_s"])
        for t in topics()
    }
    assert actual == PLAN_TOPICS


def test_topics_match_constants() -> None:
    pi = load(REPO / "protocol" / "constants.json")["pi"]
    assert load(MQTT / "topics.json")["prefix"] == pi["mqtt_topic_prefix"]
    for t in topics():
        assert t["topic"].startswith(pi["mqtt_topic_prefix"] + "/")
        if t["topic"] != "fl/v1/notify/commit":
            assert t["qos"] == pi["mqtt_qos"]
        if t["topic"].startswith("fl/v1/down/") and t["topic"] != "fl/v1/down/result/{dev}":
            assert t["expiry_s"] == pi["mqtt_downlink_expiry_s"]
        if t["topic"].startswith("fl/v1/rpc/"):
            assert t["expiry_s"] == pi["mqtt_rpc_expiry_s"]
    retained = [t["topic"] for t in topics() if t["retained"]]
    assert retained == ["fl/v1/svc/{service}/online"], "only presence is retained"


def expected_acl() -> dict[str, set[tuple[str, str]]]:
    rules: dict[str, set[tuple[str, str]]] = {s: set() for s in SERVICES}
    for t in topics():
        pattern = t["topic"].replace("{dev}", "+")
        for service in t["publishers"]:
            rules[service].add(("write", pattern.replace("{service}", service)))
        for service in t["subscribers"]:
            rules[service].add(("read", pattern.replace("{service}", "+")))
    return {f"fl-{service}": r for service, r in rules.items()}


def parse_acl(text: str) -> dict[str, set[tuple[str, str]]]:
    acl: dict[str, set[tuple[str, str]]] = {}
    user: str | None = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if parts[0] == "user":
            assert len(parts) == 2
            user = parts[1]
            assert user not in acl, f"user {user} listed twice"
            acl[user] = set()
        elif parts[0] == "topic":
            assert user is not None, "topic rule before any user"
            assert len(parts) == 3, line
            assert parts[1] in {"read", "write"}, line
            assert (parts[1], parts[2]) not in acl[user], f"duplicate rule {line}"
            acl[user].add((parts[1], parts[2]))
        else:
            pytest.fail(f"unexpected ACL line: {raw}")
    return acl


def test_acl_grants_exactly_the_topic_table() -> None:
    text = (MOSQUITTO / "fireteam.acl").read_text()
    acl = parse_acl(text)
    assert acl == expected_acl()
    for rules in acl.values():
        for _, topic in rules:
            assert "#" not in topic
            assert topic.startswith("fl/v1/")


def test_acl_downlink_publishers_are_exclusive() -> None:
    acl = parse_acl((MOSQUITTO / "fireteam.acl").read_text())
    writers = {
        topic: sorted(u for u, rules in acl.items() if ("write", topic) in rules)
        for topic in ("fl/v1/down/event-ack/+", "fl/v1/down/command/+")
    }
    assert writers == {
        "fl/v1/down/event-ack/+": ["fl-state"],
        "fl/v1/down/command/+": ["fl-outbox"],
    }


def test_broker_conf_has_p1_settings() -> None:
    pi = load(REPO / "protocol" / "constants.json")["pi"]
    lines = [
        line.split("#", 1)[0].strip()
        for line in (MOSQUITTO / "fireteam.conf").read_text().splitlines()
    ]
    settings: dict[str, str] = {}
    for line in filter(None, lines):
        key, _, value = line.partition(" ")
        assert key not in settings, f"{key} set twice"
        settings[key] = value.strip()
    assert settings["listener"] == f"{pi['mqtt_port']} {pi['mqtt_host']}"
    assert settings["allow_anonymous"] == "false"
    assert settings["per_listener_settings"] == "false"
    assert settings["password_file"] == "/etc/mosquitto/fireteam.passwd"
    assert settings["acl_file"] == "/etc/mosquitto/fireteam.acl"
    assert settings["persistence"] == "true"
    assert settings["persistence_location"] == "/var/lib/mosquitto/"
    assert settings["autosave_interval"] == "60"
    assert settings["max_queued_messages"] == "5000"
