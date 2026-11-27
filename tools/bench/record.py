"""Records the Phase 2 checks that are done by hand: the LiPo pack and the wiring rebuild.

record.py lipo --operator NAME
record.py wiring_rebuild --operator NAME
"""

from __future__ import annotations

import argparse
from typing import Any

from _common import ask, ask_number, ask_yes, finish, run


def lipo() -> dict[str, Any]:
    print(
        "Do not connect the pack until the polarity is confirmed (docs/hardware/tracker-wiring.md)."
    )
    m: dict[str, Any] = {
        "polarity_ok": ask_yes("Pack polarity measured and matches the board's + and - markings?"),
    }
    m["connector"] = "fits" if ask_yes("Does the pack's plug fit the 1.25 mm connector?") else ""
    if not m["connector"] and ask_yes("Was a short adapter made?"):
        m["connector"] = "adapter"
        m["adapter_polarity_ok"] = ask_yes("Adapter polarity measured again at the tracker end?")
    m["pack_rated_charge_ma"] = ask_number("Pack's rated maximum charge current, mA:")
    m["charge_current_ma_max"] = ask_number("Highest charge current on the USB meter, mA:")
    m["charged_full"] = ask_yes("Did the pack charge to full from the tracker's USB port?")
    m["boot_on_battery"] = ask_yes("Did the tracker boot with USB unplugged?")
    m["packet_received_on_battery"] = ask_yes(
        "Did the gateway receive a bench packet from it on battery alone?"
    )
    m["pack_temperature_note"] = ask("Pack temperature by hand during charging (free text):")
    return m


def wiring_rebuild() -> dict[str, Any]:
    return {
        "builder": ask("Name of the teammate who built the tracker:"),
        "builder_wired_first_tracker": ask_yes("Did they wire the first tracker?"),
        "document_only": ask_yes("Did they build it from docs/hardware/tracker-wiring.md alone?"),
        "document_fixes": ask("Corrections made to the document (free text, or none):"),
        "smoke_passed": ask_yes("Did tools/bench/smoke.py pass on the rebuilt tracker?"),
    }


CHECKS = {"lipo": lipo, "wiring_rebuild": wiring_rebuild}


def main() -> int:
    p = argparse.ArgumentParser(description="Record a hand-run Phase 2 check.")
    p.add_argument("check", choices=sorted(CHECKS))
    p.add_argument("--operator", required=True)
    p.add_argument("--tracker-board", default="Wireless Tracker V2")
    p.add_argument("--notes", default="")
    p.add_argument("--dry-run", action="store_true")
    args = p.parse_args()
    return finish(args.check, args, CHECKS[args.check]())


if __name__ == "__main__":
    run(main)
