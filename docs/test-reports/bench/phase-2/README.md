# Phase 2 bench results

Each file here is the result of one Phase 2 bench check, written by a script in [`tools/bench/`](../../../../tools/bench/README.md) and named after the check, for example `radio_p2p.json`.
Do not edit them by hand: `tools/test-report/run.sh 2` judges every result again from its raw measurements and reports a mismatch as a failure ([decision 0031](../../../decisions/0031-bench-scripts.md)).

A check with no file here has not been run yet, and the Phase 2 report shows its requirement as incomplete.

The [Mac USB tracker bench measurements](../../tracker-usb-bench.md) record separate RAM-only checks of USB, GNSS and the onboard radio's SPI interface. They supplement the generated phase report.
