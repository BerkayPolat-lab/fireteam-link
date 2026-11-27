"""P2-R06 inputs and buzzer check: 20 presses per button and a blind buzzer listening test."""

from __future__ import annotations

import random

from _common import ask, ask_yes, finish, open_tracker, parser, run

from fireteam_link.bench.link import TrackerConsole

PRESSES = 20
PATTERNS = ("sos", "message", "countdown", "error")


def count_presses(console: TrackerConsole, button: str) -> int:
    """Press events the firmware counted between the start and end of the operator's presses."""
    key = f"{button}_press"
    before = console.ask("inputs", "inputs")[key]
    ask(f"Press the {button} button exactly {PRESSES} times, then press Enter here.")
    events = int(console.ask("inputs", "inputs")[key] - before)
    print(f"  {events} press events")
    return events


def main() -> int:
    args = parser("inputs", tracker=True, gateway=False).parse_args()
    console = open_tracker(args)
    presses = {
        "sos": {"pressed": PRESSES, "events": count_presses(console, "sos")},
        "user": {"pressed": PRESSES, "events": count_presses(console, "user")},
    }
    print("Buzzer test: the listener must not see the screen or this terminal.")
    order = list(PATTERNS)
    random.shuffle(order)
    trials = []
    for i, pattern in enumerate(order, 1):
        ask_yes(f"Trial {i}: ready to play?")
        console.ask(f"buzz {pattern} 1", "buzz")
        heard = ""
        while heard not in PATTERNS:
            heard = ask(f"Listener's answer ({', '.join(PATTERNS)}):").lower()
        trials.append({"played": pattern, "identified": heard})
    console.close()
    return finish("inputs", args, {"presses": presses, "buzzer": trials})


if __name__ == "__main__":
    run(main)
