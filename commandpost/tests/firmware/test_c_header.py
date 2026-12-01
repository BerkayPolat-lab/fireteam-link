"""The firmware's constants header is generated from protocol/constants.json (0022, 0034)."""

import json
from pathlib import Path

import pytest

from fireteam_link.protocol import c_header

REPO = Path(__file__).resolve().parents[3]


@pytest.mark.phase2
@pytest.mark.phase3
@pytest.mark.req("P2-G5")
@pytest.mark.req("P3-R01")
@pytest.mark.decision("0022")
@pytest.mark.decision("0034")
def test_committed_header_is_current() -> None:
    assert c_header.main(["--check"]) == 0


@pytest.mark.phase2
@pytest.mark.phase3
@pytest.mark.decision("0022")
@pytest.mark.decision("0034")
def test_every_constant_has_a_macro() -> None:
    data = json.loads((REPO / "protocol/constants.json").read_text())
    text = c_header.render(data)
    for name, value in c_header.flatten(data):
        macro = c_header.macro_name(name)
        if isinstance(value, list):
            assert f"#define {macro}_COUNT {len(value)}u" in text
            assert f"#define {macro}_INIT {{" in text
        else:
            assert f"#define {macro} {c_header.literal(value)}\n" in text


@pytest.mark.phase2
@pytest.mark.decision("0022")
@pytest.mark.parametrize(
    ("value", "literal"),
    [(0, "0u"), (78, "78u"), (-148, "(-148)"), (True, "1"), (False, "0"), ("FL1", '"FL1"')],
)
def test_literals(value: object, literal: str) -> None:
    assert c_header.literal(value) == literal


@pytest.mark.phase2
@pytest.mark.decision("0022")
def test_stale_header_is_reported(tmp_path: Path) -> None:
    out = tmp_path / "constants.h"
    out.write_text("/* stale */\n")
    assert c_header.main(["--check", "--out", str(out)]) == 1
    assert c_header.main(["--out", str(out)]) == 0
    assert c_header.main(["--check", "--out", str(out)]) == 0
