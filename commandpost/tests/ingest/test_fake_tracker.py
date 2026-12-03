"""Fake-tracker drives ingest without hardware (plan Phase 5, milestone 7).

The milestone's test has two halves: fake-tracker's output matches the shared vectors byte for
byte, and it simulates several trackers, relayed traffic, retries, replays, and tampering on
demand. The last test runs `tools/fake-tracker/` itself against the real ingest service on a
pseudo-terminal, as a teammate would at a desk.
"""

import asyncio
import json
import subprocess
import sys
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.bus import MemoryBroker
from fireteam_link.bus.topics import UP_STATUS, UP_URGENT
from fireteam_link.fake_tracker import FakeGateway, FakeTracker, Fix, GatewayConfig
from fireteam_link.fake_tracker.scenario import Scenario, ScenarioConfig
from fireteam_link.fake_tracker.tracker import ActiveEvent
from fireteam_link.ingest.service import IngestConfig, IngestService
from fireteam_link.protocol.constants import CommandAckResult, MsgType, StatusFlag
from fireteam_link.protocol.framing import FrameDecoder, RadioRx
from fireteam_link.state.core import State
from fireteam_link.storage import connect, migrate
from tests.ingest.conftest import KEY_VER, REPO, VECTORS, Rig, assert_valid

pytestmark = [pytest.mark.phase5, pytest.mark.req("P5-R07")]

PACKETS = json.loads((VECTORS / "packets.json").read_text())
FRAMES = {v["name"]: v for v in json.loads((VECTORS / "frames.json").read_text())["encode"]}
UPLINKS = [v for v in PACKETS["positive"] if v["direction"] == "UPLINK"]
DOWNLINKS = [v for v in PACKETS["positive"] if v["direction"] == "DOWNLINK"]
TOOL = REPO / "tools" / "fake-tracker" / "fake_tracker.py"


def _flags(names: list[str]) -> StatusFlag:
    flags = StatusFlag(0)
    for name in names:
        flags |= StatusFlag[name]
    return flags


def _emit(vector: Any) -> bytes:
    """What fake-tracker transmits for the inputs the vector describes (before any relay)."""
    h, b = vector["header"], vector["body"]
    tracker = FakeTracker(h["src"], KEY_VER, net_id=h["net_id"], counter=h["counter"])
    assert tracker.key.hex() == vector["key_hex"]
    kind = MsgType[h["type"]]
    if kind is MsgType.COMMAND_ACK:
        return tracker.command_ack(b["cmd_id"], CommandAckResult[b["result"]])
    flags = _flags(b["flags"])
    if kind is MsgType.STATUS:
        tracker.battery_mv = b["battery_mv"]
        tracker.flags = flags
        if not flags & StatusFlag.FIX_VALID:
            tracker.no_fix_hdop_x10 = b["hdop_x10"]
            return tracker.status(moving=bool(flags & StatusFlag.MOVING))
        fix = Fix(b["fix_time"], b["lat_e7"], b["lon_e7"], b["speed_cms"], b["hdop_x10"], b["sats"])
        return tracker.status(fix, moving=bool(flags & StatusFlag.MOVING))
    tracker.flags = flags
    tracker.last_fix = Fix(b["fix_time"], b["lat_e7"], b["lon_e7"]) if b["fix_time"] else None
    tracker.events[kind] = ActiveEvent(kind, b["event_id"], attempt=b["attempt"] - 1)
    return tracker.urgent_attempt(kind)


def _radio_rx(frame: bytes) -> RadioRx:
    (decoded,) = FrameDecoder().feed(frame)
    return RadioRx.decode(decoded.payload)


@pytest.mark.decision("0002")
@pytest.mark.parametrize("vector", UPLINKS, ids=[v["name"] for v in UPLINKS])
def test_every_uplink_vector_is_reproduced_byte_for_byte(vector: Any) -> None:
    packet = _emit(vector)
    hop_count = vector["header"]["hop_count"]
    if hop_count:  # the same packet as a relay rebroadcasts it, through the fake gateway
        relay = vector["header"]["last_hop"]
        gateway = FakeGateway()
        gateway.relays[vector["header"]["src"]] = relay
        packet = _radio_rx(gateway.uplink(packet)).packet
    assert packet.hex() == vector["packet_hex"]


@pytest.mark.decision("0003")
@pytest.mark.parametrize("name", ["radio_rx_status", "radio_rx_sos_relayed"])
def test_gateway_frames_match_the_framing_vectors(name: str) -> None:
    vector = FRAMES[name]
    rx = RadioRx.decode(bytes.fromhex(vector["payload_hex"]))
    gateway = FakeGateway(
        GatewayConfig(
            rssi_dbm_x10=rx.rssi_dbm_x10, snr_db_x4=rx.snr_db_x4, freq_err_hz=rx.freq_err_hz
        ),
        uptime_ms=rx.gw_uptime_ms,
    )
    gateway._seq = vector["seq"]
    assert gateway.uplink(rx.packet, relayed_by=None).hex() == vector["encoded_hex"]


@pytest.mark.decision("0011")
@pytest.mark.parametrize("vector", DOWNLINKS, ids=[v["name"] for v in DOWNLINKS])
def test_every_downlink_vector_is_received_as_the_spec_says(vector: Any) -> None:
    h, b = vector["header"], vector["body"]
    tracker = FakeTracker(h["dst"], KEY_VER, net_id=h["net_id"])
    packet = bytes.fromhex(vector["packet_hex"])
    if h["type"] == "EVENT_ACK":
        kind = MsgType[b["event_type"]]
        tracker.events[kind] = ActiveEvent(kind, b["event_id"], attempt=1)
        assert tracker.receive(packet) is None
        assert tracker.acked(kind)
        return
    reply = tracker.receive(packet)
    assert tracker.rejected == []
    assert tracker.messages == [b["text"]]
    assert reply is not None
    again = FakeTracker(h["dst"], KEY_VER, net_id=h["net_id"], counter=tracker.counter - 1)
    assert reply == again.command_ack(b["cmd_id"], CommandAckResult.ACCEPTED)


MISSION_MS = 4 * 60_000
TICK_MS = 100


def _run_mission(rig: Rig, config: ScenarioConfig) -> Scenario:
    """The scenario wired to ingest and the real state service through the in-memory bus."""
    scenario = Scenario(config)
    with closing(connect(rig.db_path, "state")) as db:
        state = State(db, rig.broker.client("state"), rig.clock)
        state.bus.subscribe(UP_STATUS, state.uplink)
        state.bus.subscribe(UP_URGENT, state.uplink)

        def exchange(data: bytes) -> None:
            rig.ingest.feed(data)
            for _ in range(100):
                if not rig.to_gateway:
                    return
                written = bytes(rig.to_gateway)
                rig.to_gateway.clear()
                rig.ingest.feed(scenario.receive(written))
            raise AssertionError("the link did not settle")

        rig.ingest.link_up()
        exchange(b"")
        scenario.start(rig.clock.now)
        end = rig.clock.now + MISSION_MS
        while rig.clock.now < end:
            rig.clock.advance(TICK_MS)
            exchange(scenario.step(rig.clock.now))
            if rig.clock.now % 1000 == 0:
                rig.ingest.expire_inflight()
                exchange(b"")
    return scenario


@pytest.mark.decision("0009")
@pytest.mark.decision("0010")
@pytest.mark.decision("0011")
def test_scenario_simulates_trackers_relays_retries_replays_and_tampering(rig: Rig) -> None:
    config = ScenarioConfig(
        trackers=(1, 2, 3),
        relays={3: 1},
        still=frozenset({2}),
        key_ver=KEY_VER,
        sos={2: 20_000},
        man_down={3: 60_000},
        attacks={
            "replay": 7000,
            "tamper": 9000,
            "unknown": 11_000,
            "wrong_key": 13_000,
            "noise": 5000,
        },
        downlink_loss=0.6,
        seed=4,
    )
    scenario = _run_mission(rig, config)
    summary = scenario.summary()

    uplinks = rig.published("fl/v1/up/#")
    for message in uplinks:
        assert_valid(message)
    keys = [m.payload["msg_key"] for m in uplinks]
    assert len(keys) == len(set(keys)) == sum(summary["sent"].values())  # nothing leaked

    statuses = [m.payload for m in rig.published(UP_STATUS.filter)]
    by_tracker = Counter(p["dev_id"] for p in statuses)
    assert set(by_tracker) == {1, 2, 3}
    assert by_tracker[2] < by_tracker[1] / 3  # tracker 2 is still: 60 s against 10 s
    hops = {(p["dev_id"], p["link"]["hop_count"], p["link"]["last_hop"]) for p in statuses}
    assert hops == {(1, 0, 1), (2, 0, 2), (3, 1, 1)}

    urgent = Counter(
        (m.payload["dev_id"], m.payload["type"]) for m in rig.published(UP_URGENT.filter)
    )
    # Both events are retried, because the downlink loss drops acknowledgments.
    assert urgent[(2, "SOS")] > 1
    assert urgent[(3, "MAN_DOWN")] > 1
    assert [(e["type"], e["acked"]) for e in summary["urgent"]] == [
        ("SOS", True),
        ("MAN_DOWN", True),
    ]
    assert rig.count("urgent_events") == 2

    injected = summary["injected"]
    assert set(injected) == {"replay", "tamper", "unknown", "wrong_key", "noise"}
    reasons = Counter(r["reason"] for r in rig.db.execute("SELECT reason FROM rejections"))
    assert reasons["duplicate"] >= injected["replay"]
    assert reasons["sender_or_direction"] >= injected["unknown"]
    assert reasons["auth_failed"] >= injected["wrong_key"]
    assert sum(reasons.values()) == sum(v for k, v in injected.items() if k != "noise")


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pseudo-terminal")
@pytest.mark.decision("0003")
@pytest.mark.decision("0010")
async def test_command_line_tool_drives_the_real_ingest_service(tmp_path: Path) -> None:
    db, keystore, link, summary_path = (
        tmp_path / "fireteam.db",
        tmp_path / "keystore.json",
        tmp_path / "gateway",
        tmp_path / "summary.json",
    )
    migrate(db)
    tool = await asyncio.create_subprocess_exec(
        sys.executable,
        str(TOOL),
        "--relay",
        "3:1",
        "--sos",
        "2@4",
        "--attack",
        "replay@3",
        "--attack",
        "tamper@3",
        "--attack",
        "unknown@4",
        "--attack",
        "noise@2",
        "--time-scale",
        "10",
        "--duration",
        "3",
        "--link",
        str(link),
        "--keystore-out",
        str(keystore),
        "--summary",
        str(summary_path),
        stdout=subprocess.PIPE,
    )
    assert tool.stdout is not None
    first = await asyncio.wait_for(tool.stdout.readline(), 10)
    assert first.decode().startswith(f"fake gateway on {link}")
    assert keystore.stat().st_mode & 0o777 == 0o600

    broker = MemoryBroker()
    stop = asyncio.Event()
    config = IngestConfig(db, keystore, str(link), 1, reopen_delay_s=0.05)
    service = IngestService(config, asyncio.get_running_loop(), bus=broker.client("ingest"))
    task = asyncio.create_task(service.run(stop))
    try:
        assert await asyncio.wait_for(tool.wait(), 20) == 0
        summary = json.loads(summary_path.read_text())
        sent = sum(summary["sent"].values())
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while len(broker.on("fl/v1/up/#")) < sent:
            if loop.time() > deadline:
                break  # the assertions below report what is missing
            await asyncio.sleep(0.05)
    finally:
        stop.set()
        await task

    uplinks = broker.on("fl/v1/up/#")
    for message in uplinks:
        assert_valid(message)
    assert len({m.payload["msg_key"] for m in uplinks}) == len(uplinks) == sent
    statuses = [m.payload for m in broker.on(UP_STATUS.filter)]
    assert {p["dev_id"] for p in statuses} == {1, 2, 3}
    assert {p["link"]["hop_count"] for p in statuses if p["dev_id"] == 3} == {1}
    sos = broker.on(UP_URGENT.filter)
    assert len(sos) == summary["sent"]["SOS"] > 1  # no state service acknowledges, so it retries
    assert summary["hello_requests"] >= 1
    with closing(connect(db, "ingest")) as conn:
        rejected = conn.execute("SELECT count(*) FROM rejections").fetchone()[0]
    attacks = summary["injected"]
    assert rejected == attacks.get("replay", 0) + attacks.get("tamper", 0) + attacks.get(
        "unknown", 0
    )
