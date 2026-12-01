"""The bench links decode what the firmware sends, using pyserial's loopback port."""

import json

import pytest

from fireteam_link.bench.link import GatewayLink, TrackerConsole
from fireteam_link.protocol.constants import FrameType, TxStatus
from fireteam_link.protocol.framing import Heartbeat, Hello, RadioRx, TxResult, encode_frame

pytestmark = [pytest.mark.phase2, pytest.mark.decision("0031")]


def test_tracker_console_answers_with_the_matching_record() -> None:
    console = TrackerConsole("loop://")
    console.serial.write(b'I (10) tracker: noise\r\n@{"t":"imu","ok":1}\r\nfl> ')
    # The loopback also returns the command itself, which is not a record and is skipped.
    assert console.ask("imu", "imu") == {"t": "imu", "ok": 1}
    console.serial.write(b'@{"t":"error","what":"console","err":"usage"}\n')
    with pytest.raises(RuntimeError, match="usage"):
        console.ask("bat cal", "bat_cal")
    with pytest.raises(TimeoutError):
        console.ask("gnss", "gnss", seconds=0.2)
    console.close()


def test_gateway_link_keeps_every_frame_kind() -> None:
    link = GatewayLink("loop://")
    hello = Hello(0xDEADBEEF, 0, 2, 0, 1)
    frames = [
        encode_frame(FrameType.HELLO, 1, hello.encode()),
        encode_frame(FrameType.HEARTBEAT, 2, Heartbeat(5, 0, 4, 0, 7, 1).encode()),
        encode_frame(FrameType.RADIO_RX, 3, RadioRx(-401, 38, -120, 9000, b"\x01\x02").encode()),
        encode_frame(FrameType.TX_RESULT, 4, TxResult(42, TxStatus.OK, 77).encode()),
        encode_frame(FrameType.LOG, 5, b'@{"t":"health","uptime_ms":10000}'),
        encode_frame(FrameType.LOG, 6, b"I (5) gateway: ready"),
    ]
    link.serial.write(b"".join(frames))
    assert link.wait_hello(1.0) == hello
    link.poll(0.2)
    assert link.heartbeat is not None
    assert link.heartbeat.serial_errors == 7
    assert link.rx[0].packet == b"\x01\x02"
    assert link.results[42].airtime_ms == 77
    assert link.records == [{"t": "health", "uptime_ms": 10000}]
    assert link.logs == ["I (5) gateway: ready"]
    link.close()


def test_gateway_radio_dump_reassembles_bounded_log_frames() -> None:
    from fireteam_link.bench.criteria import DECIDED_RADIO

    link = GatewayLink("loop://")
    configuration = {"t": "radio_part", "id": 4294967295, "part": 1, **DECIDED_RADIO}
    details = {
        "t": "radio_part",
        "id": 4294967295,
        "part": 2,
        "chip_power_dbm": 9,
        "tcxo_mv": 1800,
        "fem": 1,
        "sync_regs": [20, 36],
        "measured_airtime_ms": 65535,
        "last_tx_len": 255,
    }
    for seq, record in enumerate((configuration, {"t": "health", "uptime_ms": 10}, details)):
        payload = ("@" + json.dumps(record, separators=(",", ":"))).encode()
        assert len(payload) <= 255
        link.serial.write(encode_frame(FrameType.LOG, seq, payload))
    link.poll(0.2)
    expected = {
        k: v
        for record in (configuration, details)
        for k, v in record.items()
        if k not in ("t", "id", "part")
    }
    assert link.records == [{"t": "health", "uptime_ms": 10}, {"t": "radio", **expected}]
    assert link.logs == []
    link.close()


@pytest.mark.parametrize("reset", ["mismatched_id", "hello", "reopen"])
def test_gateway_radio_dump_rejects_unmatched_parts(reset: str) -> None:
    link = GatewayLink("loop://")
    link.serial.write(encode_frame(FrameType.LOG, 1, b'@{"t":"radio_part","id":1,"part":1}'))
    link.poll(0.1)
    identity = 2 if reset == "mismatched_id" else 1
    if reset == "hello":
        link.serial.write(encode_frame(FrameType.HELLO, 2, Hello(1, 0, 2, 0, 1).encode()))
    elif reset == "reopen":
        link.close()
        link.reopen()
    payload = f'@{{"t":"radio_part","id":{identity},"part":2}}'.encode()
    link.serial.write(encode_frame(FrameType.LOG, 3, payload))
    link.poll(0.1)
    assert link.records == []
    link.close()
