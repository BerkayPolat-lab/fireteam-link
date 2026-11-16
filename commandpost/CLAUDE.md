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

- Never edit `uv.lock` by hand; commit it together with `pyproject.toml`.
- pytest treats warnings as errors and runs async tests automatically (`asyncio_mode = "auto"`).
- Put tests under `tests/<service>/`, mirroring `src/fireteam_link/<service>/`.
- Run: no services exist yet; each service milestone adds its run command here.
