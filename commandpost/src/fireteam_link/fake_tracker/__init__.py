"""Simulated trackers and gateway that drive ingest without hardware (plan Phase 5).

- `FakeTracker` builds every uplink message with the Phase 1 reference encoder, with its own
  counter and event IDs, and answers downlinks the way spec section 9 describes.
- `FakeGateway` speaks the serial framing of spec section 6: it wraps uplinks in `RADIO_RX`,
  answers `RADIO_TX` with `TX_RESULT`, sends `HELLO` and `HEARTBEAT`, and hands downlinks to
  the addressed tracker, optionally through a relay or with loss.
- `tamper` holds the attacks: changed bytes, replays, wrong keys, and unknown senders.

`tools/fake-tracker/fake_tracker.py` is the command-line front end.
"""

from fireteam_link.fake_tracker.gateway import FakeGateway, GatewayConfig
from fireteam_link.fake_tracker.tracker import FakeTracker, Fix
from fireteam_link.protocol.vectors import NET_ID, test_key

__all__ = [
    "NET_ID",
    "FakeGateway",
    "FakeTracker",
    "Fix",
    "GatewayConfig",
    "test_key",
]
