"""Phase 2 bench tooling: bench packets, console records, result files, and pass criteria.

The scripts in tools/bench/ drive the boards and write one JSON result file per check under
docs/test-reports/bench/phase-2/. `python -m fireteam_link.bench.verify` recomputes every verdict
from the raw measurements in those files, so the test report never trusts a typed verdict
(decision 0031).
"""
