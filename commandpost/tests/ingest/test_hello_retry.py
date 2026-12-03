"""Ingest repeats HELLO_REQ until the gateway answers (gateway bring-up on the V4)."""

import logging

import pytest

from fireteam_link.ingest.core import HELLO_RETRY_MAX_MS, HELLO_RETRY_MS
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
            rig.monotonic.advance(HELLO_RETRY_MAX_MS)
            rig.ingest.request_hello()
        rig.ingest.link_down()
    assert sum("no HELLO" in r.getMessage() for r in caplog.records) == 2
    assert rig.ingest.stats.hello_retries == 6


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
def test_retries_slow_down_and_start_over_on_a_new_link(rig: Rig) -> None:
    for _ in range(2):
        rig.ingest.link_up()
        rig.to_gateway.clear()
        sent = []
        for second in range(1, 121):
            rig.monotonic.advance(1000)
            rig.ingest.request_hello()
            if rig.to_gateway:
                sent.append(second)
                rig.to_gateway.clear()
        assert sent == [2, 6, 14, 30, 60, 90, 120]
        rig.ingest.link_down()
