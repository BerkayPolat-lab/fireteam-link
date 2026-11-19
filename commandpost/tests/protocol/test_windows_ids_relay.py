"""Replay window, relay eligibility, and logical IDs, driven by the shared vectors."""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import MsgType
from fireteam_link.protocol.ids import (
    CommandIdAllocator,
    TrackerCommandWindow,
    UrgentEventRegistry,
)
from fireteam_link.protocol.relay import Relay
from fireteam_link.protocol.replay import ReplayWindow

VECTORS = Path(__file__).resolve().parents[3] / "protocol/test-vectors"
REPLAY: dict[str, Any] = json.loads((VECTORS / "replay.json").read_text())
RELAY: dict[str, Any] = json.loads((VECTORS / "relay.json").read_text())
_IDS_FILE: dict[str, Any] = json.loads((VECTORS / "ids.json").read_text())
IDS: dict[str, Any] = {c["name"]: c for c in _IDS_FILE["cases"]}


@pytest.mark.phase1
@pytest.mark.req("P1-R09")
@pytest.mark.decision("0009")
@pytest.mark.parametrize("case", REPLAY["cases"], ids=lambda c: c["name"])
def test_replay_vector(case: dict[str, Any]) -> None:
    init = case["initial"]
    w = ReplayWindow(highest=init["highest"], seen=int(init["seen_hex"], 16))
    for step in case["steps"]:
        before = (w.highest, w.seen)
        verdict = w.check(step["counter"])
        assert (w.highest, w.seen) == before  # the pre-check never changes state
        assert str(verdict) == step["expected"], step
        if step["expected"] == "new":
            w.accept(step["counter"])
    assert w.highest == case["final"]["highest"]
    assert f"{w.seen:016x}" == case["final"]["seen_hex"]


@pytest.mark.phase1
@pytest.mark.req("P1-R09")
@pytest.mark.decision("0009")
def test_replay_vectors_cover_plan_cases() -> None:
    names = {c["name"] for c in REPLAY["cases"]}
    assert {"window_edges", "large_forward_jump", "top_of_counter_space"} <= names
    results = {s["expected"] for c in REPLAY["cases"] for s in c["steps"]}
    assert results == {"new", "duplicate", "stale"}


@pytest.mark.phase1
@pytest.mark.req("P1-R09")
@pytest.mark.decision("0009")
def test_accept_refuses_values_that_are_not_new() -> None:
    w = ReplayWindow()
    w.accept(5)
    with pytest.raises(ValueError, match="not new"):
        w.accept(5)


@pytest.mark.phase1
@pytest.mark.req("P1-R10")
@pytest.mark.decision("0010")
@pytest.mark.decision("0005")
@pytest.mark.parametrize("scenario", RELAY["scenarios"], ids=lambda s: s["name"])
def test_relay_vector(scenario: dict[str, Any]) -> None:
    relay = Relay(self_id=RELAY["relay_id"], net_id=RELAY["net_id"])
    for step in scenario["steps"]:
        got = relay.check(bytes.fromhex(step["packet_hex"]), step["now_ms"])
        assert str(got) == step["expected"]


@pytest.mark.phase1
@pytest.mark.req("P1-R10")
@pytest.mark.decision("0010")
def test_relay_vectors_cover_every_rule() -> None:
    verdicts = {s["expected"] for sc in RELAY["scenarios"] for s in sc["steps"]}
    assert verdicts == {
        "relay",
        "header_invalid",
        "not_relayable",
        "hop_limit",
        "seen",
        "rate_limited",
    }


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_event_id_block_vector() -> None:
    from fireteam_link.protocol.counters import EventIds, FakeNvs

    nvs = FakeNvs()
    ids: EventIds | None = None
    for step in IDS["event_id_blocks_restarts_wrap"]["steps"]:
        match step["op"]:
            case "boot":
                ids = EventIds(nvs, step["key_ver"])
                ids.init()
                assert ids.next == step["expected_next"]
                assert nvs.durable["ev_mark"] == step["expected_mark"]
            case "take":
                assert ids is not None
                taken = []
                for _ in range(step["count"]):
                    taken.append(ids.take())
                    if ids.refill_requested:
                        ids.reserve_block()
                assert taken == step["expected_ids"]
                assert nvs.durable["ev_mark"] == step["expected_mark"]
            case "set_stored_mark":
                nvs.durable["ev_mark"] = step["value"]


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_recency_rule_vector() -> None:
    case = IDS["urgent_recency_rule"]
    reg = UrgentEventRegistry()
    for c in case["copies"]:
        verdict = reg.record(
            c["dev_id"], c["key_ver"], c["event_id"], MsgType[c["event_type"]], c["received_at_ms"]
        )
        assert str(verdict) == c["expected"], c["note"]
        assert c["send_event_ack"]  # every copy, new or retry, is acknowledged
    verdicts = [c["expected"] for c in case["copies"]]
    assert "retry" in verdicts
    assert verdicts.count("new_event") >= 4


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_command_window_vector() -> None:
    win = TrackerCommandWindow()
    for step in IDS["tracker_command_window"]["steps"]:
        outcome = win.receive(step["cmd_id"])
        assert outcome.result.name == step["expected_result"]
        assert outcome.show == step["show"]


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_outbox_allocation_vector() -> None:
    alloc = CommandIdAllocator()
    for step in IDS["outbox_cmd_id_allocation"]["steps"]:
        assert alloc.allocate(step["dev_id"], step["key_ver"]) == step["expected_cmd_id"]


@pytest.mark.phase1
@pytest.mark.req("P1-R11")
@pytest.mark.decision("0011")
def test_outbox_warns_before_command_ids_run_out() -> None:
    alloc = CommandIdAllocator({(2, 1): 0xFFFF - 1100})
    assert not alloc.should_warn(2, 1)
    alloc.next_ids[(2, 1)] = 0xFFFF - 1000
    assert alloc.should_warn(2, 1)
