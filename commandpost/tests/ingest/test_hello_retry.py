"""Ingest repeats HELLO_REQ until the gateway answers (gateway bring-up on the V4)."""

import logging
import os
import sys
import threading
from typing import Any

import pytest
import serial

from fireteam_link.ingest.core import HELLO_RETRY_MS
from fireteam_link.ingest.serial_link import SerialLink
from fireteam_link.protocol.constants import FrameType
from fireteam_link.protocol.framing import FrameDecoder, encode_frame
from tests.ingest.conftest import Rig

pytestmark = pytest.mark.phase5


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_hello_req_repeats_until_the_gateway_answers(rig: Rig) -> None:
    rig.ingest.link_up()
    rig.to_gateway.clear()  # the first HELLO_REQ is lost

    rig.ingest.request_hello()
    assert not rig.to_gateway  # too soon to ask again

    rig.monotonic.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert rig.to_gateway  # asked again
    rig.pump()
    assert rig.ingest.gateway_ready

    rig.monotonic.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert not rig.to_gateway  # answered: no more requests
    assert rig.ingest.stats.hello_retries == 1


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_no_hello_req_while_the_link_is_closed(rig: Rig) -> None:
    rig.ingest.request_hello()
    assert not rig.to_gateway  # never opened

    rig.connect_link()
    rig.ingest.link_down()
    rig.to_gateway.clear()
    rig.monotonic.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert not rig.to_gateway


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_a_wall_clock_jump_back_does_not_stop_the_retries(rig: Rig) -> None:
    rig.ingest.link_up()
    rig.to_gateway.clear()
    rig.clock.advance(-3_600_000)
    rig.monotonic.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert rig.to_gateway


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_the_first_retry_of_every_link_is_logged(
    rig: Rig, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.INFO, logger="fireteam_link.ingest")
    for _ in range(2):
        rig.ingest.link_up()
        for _ in range(3):
            rig.monotonic.advance(HELLO_RETRY_MS)
            rig.ingest.request_hello()
        rig.ingest.link_down()
    assert sum("no HELLO" in r.getMessage() for r in caplog.records) == 2
    assert rig.ingest.stats.hello_retries == 6


@pytest.mark.skipif(sys.platform == "win32", reason="needs a POSIX pseudo-terminal")
@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_a_board_that_stops_reading_does_not_block_writes_forever(
    caplog: pytest.LogCaptureFixture,
) -> None:
    master, slave = os.openpty()
    up = threading.Event()
    link = SerialLink(os.ttyname(slave), lambda _: None, up.set, lambda: None)
    link.start()
    try:
        assert up.wait(5)
        writer = threading.Thread(target=link.write, args=(b"x" * 1_000_000,), daemon=True)
        writer.start()
        writer.join(10)
        assert not writer.is_alive()
        assert "serial write failed" in caplog.text
    finally:
        os.close(master)
        os.close(slave)
        link.stop()


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_a_second_answer_to_a_retried_request_is_not_a_change(rig: Rig) -> None:
    rig.connect_link()
    before = rig.count("changes")
    rig.ingest._send_hello_req()
    rig.pump()
    assert rig.count("changes") == before


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_a_port_without_write_timeouts_still_opens(monkeypatch: pytest.MonkeyPatch) -> None:
    real = serial.serial_for_url

    def no_write_timeout(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("write_timeout") is not None:
            raise NotImplementedError
        return real(*args, **kwargs)

    monkeypatch.setattr(serial, "serial_for_url", no_write_timeout)
    up = threading.Event()
    link = SerialLink("loop://", lambda _: None, up.set, lambda: None)
    link.start()
    try:
        assert up.wait(5)
    finally:
        link.stop()


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_a_partial_frame_costs_only_itself() -> None:
    class Port:
        def __init__(self) -> None:
            self.out = b""
            self.stuck = True

        def write(self, data: bytes) -> None:
            if self.stuck:
                self.out += data[: len(data) // 2]
                raise serial.SerialTimeoutException("Write timeout")
            self.out += data

    link = SerialLink("unused", lambda _: None, lambda: None, lambda: None)
    port = Port()
    link._port = port
    first, second = (encode_frame(FrameType.HELLO_REQ, seq, b"") for seq in (1, 2))
    link.write(first)
    assert link.is_open
    port.stuck = False
    link.write(second)
    assert [f.seq for f in FrameDecoder().feed(port.out)] == [2]
    port.out = b""
    link.write(second)
    assert port.out == second  # the extra delimiter is sent once
