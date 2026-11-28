"""P3-R01 on hardware: the crypto and nonce vectors on the ESP32-S3's AES peripheral.

Flash the vector service first (from firmware/):
    idf.py -C common/test_apps/crypto_vectors -p <port> flash
then run this script with --tracker <port>. It sends every vector of protocol/test-vectors/ to
the board and compares the answers byte for byte (decision 0035).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from _common import finish, parser, run

from fireteam_link.bench.link import TrackerConsole
from fireteam_link.bench.phase3 import run_crypto_vectors

TIMEOUT_S = 3.0


def main() -> int:
    args = parser("crypto_vectors", tracker=True, gateway=False).parse_args()
    board = TrackerConsole(args.tracker)

    def ask(command: str, kind: str) -> Mapping[str, Any]:
        return board.ask(command, kind, TIMEOUT_S)

    info = ask("info", "crypto_info")
    cases = run_crypto_vectors(ask)
    board.close()
    for c in cases:
        if not c["ok"]:
            print(f"  FAIL {c['set']} {c['name']}: {c['detail']}")
    print(f"{sum(c['ok'] for c in cases)} of {len(cases)} cases match")
    measurements = {"hw_aes": info["hw_aes"], "hw_gcm": info["hw_gcm"], "cases": cases}
    return finish("crypto_vectors", args, measurements)


if __name__ == "__main__":
    run(main)
