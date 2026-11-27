"""P2-R08 gateway check: 1000 frames echoed over the air, then a USB unplug and replug.

The tracker runs in echo mode and sends every packet it receives straight back, so each
RADIO_TX frame from this script must come back as a RADIO_RX frame with the same bytes
(decision 0029). Only the gateway is connected to this computer; the tracker can run on USB power.
"""

from __future__ import annotations

import os
import time
from typing import Any

from _common import ask_yes, finish, open_gateway, parser, run

from fireteam_link.bench.link import GatewayLink
from fireteam_link.protocol.constants import MAX_PACKET_LEN, TxStatus

FRAMES = 1000
AFTER_REPLUG = 20
ECHO_TIMEOUT_S = 3.0
BUSY_RETRIES = 5


def exchange(link: GatewayLink, ref: int, packet: bytes) -> tuple[bool, int, bool]:
    """Sends one packet, resending while the channel is busy.

    Returns whether it was echoed, how many other packets arrived meanwhile, and whether any
    TX_RESULT was not OK.
    """
    stray = 0
    not_ok = False
    for _ in range(BUSY_RETRIES):
        link.rx.clear()
        link.results.pop(ref, None)
        link.transmit(ref, packet)
        busy = False
        deadline = time.monotonic() + ECHO_TIMEOUT_S
        while time.monotonic() < deadline:
            link.poll(0.02)
            for rx in link.rx:
                if rx.packet == packet:
                    return True, stray, not_ok
                stray += 1
            link.rx.clear()
            result = link.results.get(ref)
            if result is not None and result.status != TxStatus.OK:
                not_ok = True
                busy = result.status == TxStatus.CHANNEL_BUSY
                break
        if not busy:
            break
    return False, stray, not_ok


def frame(i: int) -> bytes:
    """Every eighth frame has the maximum packet length; the rest vary from 3 bytes up."""
    length = MAX_PACKET_LEN if i % 8 == 0 else 3 + (i * 37) % (MAX_PACKET_LEN - 3)
    return i.to_bytes(2, "little") + b"\xa5" + os.urandom(length - 3)


def last_heartbeat(link: GatewayLink, seconds: float = 7.0) -> int:
    link.heartbeat = None
    deadline = time.monotonic() + seconds
    while link.heartbeat is None and time.monotonic() < deadline:
        link.poll(0.1)
    if link.heartbeat is None:
        raise TimeoutError("no HEARTBEAT from the gateway")
    return link.heartbeat.serial_errors


def main() -> int:
    args = parser("gateway_loopback", tracker=False, gateway=True).parse_args()
    ask_yes("Is the tracker running and set to `mode echo` on its console?")
    link = open_gateway(args)

    echoed = mismatched = max_len = tx_not_ok = 0
    for i in range(FRAMES):
        packet = frame(i)
        max_len += len(packet) == MAX_PACKET_LEN
        ok, extra, tx_fine = exchange(link, i & 0xFFFF, packet)
        echoed += ok
        mismatched += extra
        tx_not_ok += not tx_fine
        if (i + 1) % 100 == 0:
            print(f"  {i + 1}/{FRAMES} sent, {echoed} echoed")

    boot_before = link.wait_hello().boot_id
    errors_before = last_heartbeat(link)
    link.close()
    ask_yes("Unplug the gateway's USB cable, wait 20 s, and plug it back in. Done?")
    for _ in range(20):
        try:
            link.reopen()
            break
        except OSError:
            time.sleep(0.5)
    hello = link.wait_hello()
    errors_after = last_heartbeat(link)
    after = sum(exchange(link, 0x8000 + i, frame(i + 1))[0] for i in range(AFTER_REPLUG))
    link.close()

    measurements: dict[str, Any] = {
        "sent": FRAMES,
        "echoed": echoed,
        "mismatched": mismatched,
        "max_length_sent": max_len,
        "tx_results_not_ok": tx_not_ok,
        "replug": {
            "frames_after_replug": after,
            "boot_id_before": boot_before,
            "boot_id_after": hello.boot_id,
            "serial_errors_before": errors_before,
            "serial_errors_after": errors_after,
        },
    }
    return finish("gateway_loopback", args, measurements)


if __name__ == "__main__":
    run(main)
