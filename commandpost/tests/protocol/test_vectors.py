"""Shared test vectors (plan.md Phase 1, Shared artifacts, milestone 3).

Regenerating the vectors from the reference produces no diff, so the committed vectors and the
reference cannot drift apart.
"""

import json
from pathlib import Path

import pytest

from fireteam_link.protocol import vectors

pytestmark = [pytest.mark.phase1, pytest.mark.req("P1-R19"), pytest.mark.decision("0001")]

COMMITTED = Path(__file__).resolve().parents[3] / "protocol/test-vectors"


def test_regeneration_produces_no_diff(tmp_path: Path) -> None:
    assert vectors.main(["--out", str(tmp_path)]) == 0
    for name in vectors.FILES:
        assert (tmp_path / name).read_text() == (COMMITTED / name).read_text(), name


def test_check_mode_passes_on_committed_vectors() -> None:
    assert vectors.main(["--check", "--out", str(COMMITTED)]) == 0


def test_check_mode_fails_on_drift(tmp_path: Path) -> None:
    vectors.main(["--out", str(tmp_path)])
    path = tmp_path / "replay.json"
    path.write_text(path.read_text().replace('"new"', '"stale"', 1))
    assert vectors.main(["--check", "--out", str(tmp_path)]) == 1


def test_every_committed_file_comes_from_the_generator() -> None:
    assert {p.name for p in COMMITTED.glob("*.json")} == set(vectors.FILES)
    for name in vectors.FILES:
        data = json.loads((COMMITTED / name).read_text())
        assert data["generator"] == vectors.GENERATOR
        assert data["description"]


def test_generation_is_deterministic() -> None:
    for builder in vectors.FILES.values():
        assert vectors.render(builder) == vectors.render(builder)
