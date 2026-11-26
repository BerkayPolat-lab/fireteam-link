"""The bench links decode what the firmware sends, using pyserial's loopback port."""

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
