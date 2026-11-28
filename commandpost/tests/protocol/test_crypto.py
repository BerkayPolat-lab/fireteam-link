"""Keys, nonces, and relay metadata protection (plan.md Phase 1, Security and ordering)."""

import json
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import AAD_LEN, NONCE_LEN, Direction
from fireteam_link.protocol.crypto import build_nonce
from fireteam_link.protocol.vectors import check_relay_metadata

VECTORS = Path(__file__).resolve().parents[3] / "protocol/test-vectors"
PACKETS: dict[str, Any] = json.loads((VECTORS / "packets.json").read_text())
NONCES: dict[str, Any] = json.loads((VECTORS / "nonces.json").read_text())


@pytest.mark.phase1
@pytest.mark.req("P1-R06")
@pytest.mark.decision("0007")
def test_vectors_use_a_distinct_key_per_device() -> None:
    keys_by_device: dict[int, set[str]] = {}
    for v in PACKETS["positive"]:
        h = v["header"]
        device = h["src"] or h["dst"]
        keys_by_device.setdefault(device, set()).add(v["key_hex"])
    assert all(len(keys) == 1 for keys in keys_by_device.values())
    all_keys = [next(iter(k)) for k in keys_by_device.values()]
    assert len(set(all_keys)) == len(all_keys) >= 4


@pytest.mark.phase1
@pytest.mark.req("P1-R06")
@pytest.mark.decision("0007")
@pytest.mark.parametrize(
    "v", PACKETS["cross_key"], ids=lambda v: f"sealed{v['sealed_by']}-opened{v['opened_with']}"
)
def test_packet_sealed_with_one_key_fails_with_another(v: dict[str, Any]) -> None:
    got = check_relay_metadata({"key_hex": v["key_hex"], "packet_hex": v["packet_hex"]})
    assert got == v["expected"]


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
@pytest.mark.parametrize("v", NONCES["vectors"], ids=lambda v: v["note"])
def test_nonce_vector(v: dict[str, Any]) -> None:
    nonce = build_nonce(Direction[v["direction"]], v["net_id"], v["src"], v["dst"], v["counter"])
    assert nonce.hex() == v["nonce_hex"]
    assert len(nonce) == NONCE_LEN


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_nonce_vectors_cover_both_directions_and_counter_edges() -> None:
    vectors = NONCES["vectors"]
    assert {v["direction"] for v in vectors} == {"UPLINK", "DOWNLINK"}
    counters = {v["counter"] for v in vectors}
    assert {1, 0xFF, 0x100, 0xFFFFFFFF} <= counters


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
def test_directions_never_share_a_nonce() -> None:
    up = build_nonce(Direction.UPLINK, 1, 2, 0, 1)
    down = build_nonce(Direction.DOWNLINK, 1, 2, 0, 1)
    assert up != down
    with pytest.raises(ValueError, match="counter"):
        build_nonce(Direction.UPLINK, 1, 2, 0, 1 << 32)


@pytest.mark.phase1
@pytest.mark.req("P1-R08")
@pytest.mark.decision("0008")
@pytest.mark.parametrize("v", PACKETS["positive"], ids=lambda v: v["name"])
def test_packet_vector_nonce_and_aad(v: dict[str, Any]) -> None:
    h = v["header"]
    packet = bytes.fromhex(v["packet_hex"])
    nonce = build_nonce(Direction[v["direction"]], h["net_id"], h["src"], h["dst"], h["counter"])
    assert nonce.hex() == v["nonce_hex"]
    assert packet[:AAD_LEN][1:4] == bytes((h["net_id"], h["src"], h["dst"]))


@pytest.mark.phase1
@pytest.mark.req("P1-R10")
@pytest.mark.decision("0010")
@pytest.mark.parametrize("v", PACKETS["relay_metadata"], ids=lambda v: v["name"])
def test_relay_metadata_vector(v: dict[str, Any]) -> None:
    assert check_relay_metadata(v) == v["expected"]


@pytest.mark.phase1
@pytest.mark.req("P1-R10")
@pytest.mark.decision("0010")
def test_relay_metadata_vectors_cover_every_end_to_end_field() -> None:
    names = {v["name"] for v in PACKETS["relay_metadata"]}
    for field in ("ver_type", "net_id", "src", "dst", "counter_byte_0", "counter_byte_3"):
        assert f"changed_{field}_fails" in names
    assert any(n.startswith("changed_body_byte") for n in names)
    assert any(n.startswith("changed_tag_byte") for n in names)
    accepted = [v for v in PACKETS["relay_metadata"] if v["expected"] == "accepted"]
    assert len(accepted) == 2
