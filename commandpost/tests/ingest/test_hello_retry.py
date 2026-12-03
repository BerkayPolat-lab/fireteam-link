"""Ingest repeats HELLO_REQ until the gateway answers (gateway bring-up on the V4)."""

import pytest

from fireteam_link.ingest.core import HELLO_RETRY_MS
from tests.ingest.conftest import Rig

pytestmark = pytest.mark.phase5


@pytest.mark.req("P5-R01")
@pytest.mark.decision("0029")
def test_hello_req_repeats_until_the_gateway_answers(rig: Rig) -> None:
    rig.ingest.link_up()
    rig.to_gateway.clear()  # the first HELLO_REQ is lost

    rig.ingest.request_hello()
    assert not rig.to_gateway  # too soon to ask again

    rig.clock.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert rig.to_gateway  # asked again
    rig.pump()
    assert rig.ingest.gateway_ready

    rig.clock.advance(HELLO_RETRY_MS)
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
    rig.clock.advance(HELLO_RETRY_MS)
    rig.ingest.request_hello()
    assert not rig.to_gateway
