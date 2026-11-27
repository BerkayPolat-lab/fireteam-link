# Command post

Raspberry Pi services for Fireteam Link, in the Python package `fireteam_link` (`src/fireteam_link/{ingest,state,outbox,api,storage,bus}`).

## Build, run, and test

Python 3.13 (pinned in `.python-version`), managed with uv 0.13.8 or newer.
Run every command from `commandpost/`.
CI runs the same checks in the `commandpost` job of `.github/workflows/ci.yml`.

| Task | Command |
| --- | --- |
| Install or update the environment | `uv sync` |
| Lint | `uv run ruff check .` (add `--fix` to apply fixes) |
| Format | `uv run ruff format .` |
| Type check (strict) | `uv run mypy` |
| Test | `uv run pytest` |
| Test with coverage | `uv run pytest --cov` |
| Build wheel and sdist | `uv build` |
| Add a dependency | `uv add <pkg>` or `uv add --dev <pkg>` |
| Phase 1 protocol tests | `uv run pytest -m phase1` |
| Regenerate the test vectors | `uv run python -m fireteam_link.protocol.vectors` |
| Check the vectors match the reference | `uv run python -m fireteam_link.protocol.vectors --check` |
| Airtime and channel load table | `uv run python -m fireteam_link.protocol.airtime` |
| Channel simulation (latency and retry limits) | `uv run python -m fireteam_link.protocol.channel_sim` |
| Phase 2 tests | `uv run pytest -m phase2` |
| Regenerate the firmware constants header | `uv run python -m fireteam_link.protocol.c_header` |
| Check the firmware constants header is current | `uv run python -m fireteam_link.protocol.c_header --check` |
| Re-check recorded bench results | `uv run python -m fireteam_link.bench.verify <check> [...]` (exit 77: not recorded yet) |

- Never edit `uv.lock` by hand; commit it together with `pyproject.toml`.
- pytest treats warnings as errors and runs async tests automatically (`asyncio_mode = "auto"`).
- Put tests under `tests/<service>/`, mirroring `src/fireteam_link/<service>/`.
- `src/fireteam_link/protocol/` is the Python reference for the wire contract in `protocol/spec.md`; it generates `protocol/test-vectors/`, and the services reuse it.
  After changing it, regenerate the vectors and commit them; `test_vectors.py` fails if they drift.
- Every test is marked with its phase (`pytest.mark.phase1`), and with `pytest.mark.req("P1-Rxx")` and `pytest.mark.decision("nnnn")` where it verifies a plan requirement or a decision record; the test report (`tools/test-report/`) reads these markers.
- Ruff also lints and formats the repository scripts in `../tools` (CI runs `uv run ruff check . ../tools`).
- `src/fireteam_link/bench/` is the Phase 2 bench tooling: the bench packet, the boards' `@{...}` records, the serial links, the pass criteria, and the result files that `tools/bench/` writes ([decision 0031](../docs/decisions/0031-bench-scripts.md)).
- `tests/firmware/` checks the firmware against the documents: the pin headers against decision 0021 and the wiring document, and the generated constants header.
- Run: no services exist yet; each service milestone adds its run command here.
