"""Shared fixtures for the Phase 1 protocol tests."""

import json
from pathlib import Path
from typing import Any

import pytest

REPO = Path(__file__).resolve().parents[3]
PROTOCOL = REPO / "protocol"
VECTORS = PROTOCOL / "test-vectors"


@pytest.fixture(scope="session")
def repo() -> Path:
    return REPO


@pytest.fixture(scope="session")
def constants() -> dict[str, Any]:
    data: dict[str, Any] = json.loads((PROTOCOL / "constants.json").read_text())
    return data
