"""Serial framing (plan.md Phase 1, Radio and firmware, milestone 2)."""

import json
import random
from pathlib import Path
from typing import Any

import pytest

from fireteam_link.protocol.constants import FRAME_MAX_ENCODED, FRAME_MAX_PAYLOAD, FrameType
from fireteam_link.protocol.framing import (
    FrameDecoder,
    Heartbeat,
    Hello,
    PayloadError,
    RadioRx,
    RadioTx,
    TxResult,
    cobs_decode,
    cobs_encode,
    crc16_ccitt_false,
    decode_log,
    encode_frame,
)

pytestmark = [pytest.mark.phase1, pytest.mark.req("P1-R02"), pytest.mark.decision("0003")]

VECTORS = json.loads(
    (Path(__file__).resolve().parents[3] / "protocol/test-vectors/frames.json").read_text()
)


def test_crc_is_ccitt_false() -> None:
    assert crc16_ccitt_false(b"123456789") == 0x29B1  # the standard check value


@pytest.mark.parametrize(
    ("raw", "encoded"),
    [
        (b"", "01"),
        (b"\x00", "0101"),
        (b"\x00\x00", "010101"),
        (b"\x11\x22\x00\x33", "0311220233"),
        (bytes(range(1, 255)), "ff" + bytes(range(1, 255)).hex()),
        (bytes(range(1, 256)), "ff" + bytes(range(1, 255)).hex() + "02ff"),
    ],
)
def test_cobs_matches_published_examples(raw: bytes, encoded: str) -> None:
    assert cobs_encode(raw).hex() == encoded
    assert cobs_decode(bytes.fromhex(encoded)) == raw


@pytest.mark.parametrize("v", VECTORS["encode"], ids=lambda v: v["name"])
def test_encode_vector(v: dict[str, Any]) -> None:
    encoded = encode_frame(FrameType[v["frame_type"]], v["seq"], bytes.fromhex(v["payload_hex"]))
    assert encoded.hex() == v["encoded_hex"]
    frames = FrameDecoder().feed(encoded)
    assert [(f.type.name, f.seq, f.payload.hex()) for f in frames] == [
        (v["frame_type"], v["seq"], v["payload_hex"])
    ]


@pytest.mark.parametrize("length", range(FRAME_MAX_PAYLOAD + 1))
def test_round_trip_every_length_with_delimiter_bytes(length: int) -> None:
    rng = random.Random(length)
    for fill in ("random", "zeros", "zero_heavy"):
        if fill == "random":
            payload = rng.randbytes(length)
        elif fill == "zeros":
            payload = bytes(length)
        else:
            payload = bytes(rng.choice((0, 0, 0, 1, 0xFF)) for _ in range(length))
        encoded = encode_frame(FrameType.LOG, length % 256, payload)
        assert 0 not in encoded[:-1]
        assert encoded[-1] == 0
        assert len(encoded) <= FRAME_MAX_ENCODED
        (frame,) = FrameDecoder().feed(encoded)
        assert frame.payload == payload


def test_payload_longer_than_maximum_is_refused() -> None:
    with pytest.raises(ValueError, match="255"):
        encode_frame(FrameType.LOG, 0, bytes(256))


@pytest.mark.parametrize("v", VECTORS["stream"], ids=lambda v: v["name"])
def test_stream_vector(v: dict[str, Any]) -> None:
    decoder = FrameDecoder()
    frames = []
    for chunk in v["chunks_hex"]:
        frames += decoder.feed(bytes.fromhex(chunk))
    assert [
        {"frame_type": f.type.name, "seq": f.seq, "payload_hex": f.payload.hex()} for f in frames
    ] == v["expected_frames"]
    stats = decoder.stats
    assert {k: getattr(stats, k) for k in v["expected_stats"]} == v["expected_stats"]


def test_stream_vectors_cover_plan_cases() -> None:
    names = {v["name"] for v in VECTORS["stream"]}
    for case in ("corrupted_crc", "garbage_between", "oversize", "split", "missing_delimiter"):
        assert any(case in n for n in names), case


@pytest.mark.parametrize("seed", range(20))
def test_recovers_from_random_garbage_without_losing_the_next_frame(seed: int) -> None:
    rng = random.Random(seed)
    valid = encode_frame(FrameType.HELLO, 5, Hello(seed, 1, 2, 3, 1).encode())
    garbage = rng.randbytes(rng.randrange(1, 700))
    decoder = FrameDecoder()
    stream = garbage + b"\x00" + valid
    frames = []
    pos = 0
    while pos < len(stream):  # random read sizes, as a serial port delivers
        step = rng.randrange(1, 64)
        frames += decoder.feed(stream[pos : pos + step])
        pos += step
    assert frames[-1].type is FrameType.HELLO
    assert frames[-1].seq == 5


def test_payload_codecs_round_trip() -> None:
    rx = RadioRx(-874, 29, -1200, 3_600_000, b"\x21" * 45)
    assert RadioRx.decode(rx.encode()) == rx
    tx = RadioTx(42, b"\xa5" * 50)
    assert RadioTx.decode(tx.encode()) == tx
    for status in range(5):
        r = TxResult.decode(bytes((42, 0, status, 113, 0)))
        assert r.encode() == bytes((42, 0, status, 113, 0))
    hello = Hello(0xA1B2C3D4, 0, 1, 0, 1)
    assert Hello.decode(hello.encode()) == hello
    hb = Heartbeat(1, 2, 3, 4, 5, 6)
    assert Heartbeat.decode(hb.encode()) == hb
    assert decode_log(b"ok \xff") == "ok �"


def test_payload_codecs_reject_bad_lengths() -> None:
    with pytest.raises(PayloadError):
        TxResult.decode(b"\x00" * 4)
    with pytest.raises(PayloadError):
        TxResult.decode(bytes((1, 0, 9, 0, 0)))
    with pytest.raises(PayloadError):
        RadioRx.decode(b"\x00" * 11)
    with pytest.raises(PayloadError):
        Hello.decode(b"\x00" * 7)
